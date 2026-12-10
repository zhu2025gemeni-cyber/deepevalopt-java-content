package com.deepevalopt.diagnose;

import com.deepevalopt.config.Config;
import com.deepevalopt.evaluator.EvalResult;
import com.deepevalopt.geval.GEval;
import com.deepevalopt.trace.Trace;
import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.*;
import java.util.*;

/**
 * LLM 增强归因/精炼（Stage 3 Tier 2）：规则未覆盖的尾巴归因 + 每任务证据精炼。
 * <p>设计同 Go 版 pkg/diagnose/llmattr.go（两版独立、行为对齐、互不引用）：
 * <ul>
 *   <li>规则是确定性基线；LLM 只做规则做不到的两件事——尾巴 case 归因、结合证据写根因/建议。</li>
 *   <li>任何 LLM 调用失败返回 null，调用方降级回纯规则（source=rule），不中断流程。</li>
 *   <li>traces_dir 不存在 / judge 未配 / llm_enhance=false → available=false，全程纯规则。</li>
 * </ul>
 */
public class LlmAttributor {

    /** LLM 尾巴归因结果 */
    public static class LlmAttr {
        public String layer, action, rootCause;
        public double confidence;
    }

    /** LLM 证据精炼结果（每任务一次） */
    public static class LlmRefine {
        public String rootCause, recommendation;
        public double confidence;
    }

    /** 一条受影响 Trace 的证据（精炼 prompt 用） */
    public static class EvidenceTrace {
        public String id, question, finalAnswer;
        public List<String> claimsUnsupported = new ArrayList<>();
        public double severity;
    }

    private final GEval geval;
    private final String tracesDir;
    private final boolean available;

    public LlmAttributor(Config cfg) {
        this.tracesDir = cfg.eval.traces_dir;
        boolean ok = llmEnhanceOn(cfg)
                && cfg.judge.base_url != null && !cfg.judge.base_url.isEmpty()
                && cfg.judge.model != null && !cfg.judge.model.isEmpty()
                && Files.isDirectory(Paths.get(tracesDir));
        this.geval = ok ? new GEval(cfg.judge.base_url, cfg.judge.api_key, cfg.judge.model) : null;
        this.available = ok;
    }

    public boolean available() { return available; }

    private static boolean llmEnhanceOn(Config cfg) {
        return cfg.optimize.llm_enhance == null || cfg.optimize.llm_enhance; // 缺省开启
    }

    /** 对一条规则未归因的低分 Trace 做 LLM 归因。失败/不可用返回 null。 */
    public LlmAttr attribute(String tid, List<EvalResult> rs) {
        if (!available) return null;
        Trace t;
        try { t = Trace.load(Paths.get(tracesDir, tid + ".json").toString()); }
        catch (Exception e) { return null; }

        String rids = String.join(", ", retrievalIDs(t));
        if (rids.isEmpty()) rids = "（无检索）";
        List<String> uns = unsupportedClaims(rs);
        String unsStr = uns.isEmpty() ? "无" : String.join("；", uns);
        StringBuilder sub = new StringBuilder();
        for (EvalResult r : rs) sub.append(String.format("- %s: score=%.2f  %s%n", r.evaluator, r.score, r.reason));

        String prompt = String.format(
                "你是 RAG/Agent 应用的诊断归因专家。下面是一条低分但规则引擎未能归因的 Trace。请判断失败主要属于哪个优化层，给出根因与置信度。\n\n" +
                        "【问题】%s\n【System Prompt】%s\n【检索命中段 ID】%s（只有 ID，无正文）\n【最终回答】%s\n" +
                        "【不支持/矛盾的声明】%s\n【评测子指标】\n%s\n" +
                        "可选层：检索层 / Prompt层 / Skill层 / Tool层。\n" +
                        "只输出一个 JSON 对象，不要 markdown 包裹、不要解释：\n" +
                        "{\"layer\":\"...\",\"action\":\"一句话优化动作\",\"root_cause\":\"为什么低分的根因（引用上面的证据）\",\"confidence\":0.0~1.0}",
                t.question, t.system_prompt, rids, t.final_answer, unsStr, sub.toString());

        String text;
        try { text = geval.chat(prompt); } catch (Exception e) { return null; }
        JsonNode obj = JsonExtract.extractObject(text);
        if (obj == null) return null;
        String layer = JsonExtract.str(obj, "layer"), action = JsonExtract.str(obj, "action");
        if (layer.isEmpty() || action.isEmpty()) return null;
        LlmAttr a = new LlmAttr();
        a.layer = layer;
        a.action = action;
        a.rootCause = JsonExtract.str(obj, "root_cause");
        a.confidence = JsonExtract.num(obj, "confidence");
        return a;
    }

    /** 对一个优化任务，读受影响失败 Trace 证据，产出证据化根因+建议。失败/不可用返回 null。 */
    public LlmRefine refine(String layer, String action, String dimension, List<EvidenceTrace> evs) {
        if (!available || evs == null || evs.isEmpty()) return null;
        StringBuilder eb = new StringBuilder();
        for (EvidenceTrace ev : evs) {
            String uns = (ev.claimsUnsupported == null || ev.claimsUnsupported.isEmpty()) ? "无" : String.join("；", ev.claimsUnsupported);
            eb.append(String.format("- %s: 问题=\"%s\" 回答=\"%s\" 不支持声明=%s 缺口=%.2f%n",
                    ev.id, ev.question, ev.finalAnswer, uns, ev.severity));
        }
        String prompt = String.format(
                "你是 RAG/Agent 应用优化专家。归因引擎给出了一个优化任务（层+动作+维度），并附上受影响的失败 Trace 证据。请基于证据给出根因和可执行建议。\n\n" +
                        "【任务】优化层=%s；动作=\"%s\"；维度=\"%s\"\n【受影响失败 Trace 证据（最多 3 条）】\n%s\n" +
                        "只输出一个 JSON 对象，不要 markdown 包裹：\n" +
                        "{\"root_cause\":\"基于证据的根因\",\"recommendation\":\"具体可执行建议（调参/改 prompt/换模型等）\",\"confidence\":0.0~1.0}",
                layer, action, dimension, eb.toString());

        String text;
        try { text = geval.chat(prompt); } catch (Exception e) { return null; }
        JsonNode obj = JsonExtract.extractObject(text);
        if (obj == null) return null;
        String rc = JsonExtract.str(obj, "root_cause"), rec = JsonExtract.str(obj, "recommendation");
        if (rc.isEmpty() && rec.isEmpty()) return null;
        LlmRefine r = new LlmRefine();
        r.rootCause = rc;
        r.recommendation = rec;
        r.confidence = JsonExtract.num(obj, "confidence");
        return r;
    }

    /** 为一条受影响 Trace 组装精炼证据：读问题/回答，从评测结果取不支持声明。 */
    public static EvidenceTrace buildEvidence(String tracesDir, String tid, List<EvalResult> rs, double sev) {
        EvidenceTrace ev = new EvidenceTrace();
        ev.id = tid;
        ev.severity = sev;
        try {
            Trace t = Trace.load(Paths.get(tracesDir, tid + ".json").toString());
            ev.question = t.question;
            ev.finalAnswer = t.final_answer;
        } catch (Exception ignored) { /* Trace 缺失也返回部分证据 */ }
        ev.claimsUnsupported = unsupportedClaims(rs);
        return ev;
    }

    /** 从评测结果里找 rag 的 claims_unsupported */
    @SuppressWarnings("unchecked")
    private static List<String> unsupportedClaims(List<EvalResult> rs) {
        for (EvalResult r : rs) {
            if ("rag".equals(r.evaluator) && r.details != null) {
                Object v = r.details.get("claims_unsupported");
                if (v instanceof List) {
                    List<String> out = new ArrayList<>();
                    for (Object o : (List<?>) v) if (o != null) out.add(o.toString());
                    return out;
                }
            }
        }
        return new ArrayList<>();
    }

    private static List<String> retrievalIDs(Trace t) {
        for (Trace.Step s : t.steps) {
            if ("retrieval".equals(s.type) && s.retrieval_ids != null && !s.retrieval_ids.isEmpty()) return s.retrieval_ids;
        }
        return new ArrayList<>();
    }
}
