package com.deepevalopt.diagnose;

import com.deepevalopt.config.Config;
import com.deepevalopt.evaluator.EvalResult;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.File;
import java.nio.file.*;
import java.util.*;

/** 诊断与归因：读 eval_results.json → 归因引擎（规则 baseline + LLM 尾巴兜底）→ Level 1 诊断报告 */
public class Diagnose {
    private static final ObjectMapper M = new ObjectMapper();

    public static class Attribution {
        public String dimension, layer, action;
        public String source;       // rule | rule+llm | llm | rule(degraded)
        public double severity;
        public double confidence;   // 规则归因=1.0
    }

    /** 按优化层汇总归因（生成报告用） */
    private static class LayerAgg {
        int count;
        double sev;
        boolean hasLLM;
        Map<String, Integer> actions = new LinkedHashMap<>();
    }

    public static void generateReport(Config cfg) throws Exception {
        String resultsDir = cfg.eval.results_dir;
        var all = M.readValue(new File(resultsDir, "eval_results.json"),
                new TypeReference<Map<String, List<EvalResult>>>() {});

        // LLM 引擎（不可用→全程纯规则，保留"只需 eval_results.json"的解耦）
        LlmAttributor engine = new LlmAttributor(cfg);

        Map<String, double[]> sums = new HashMap<>();
        for (var rs : all.values()) for (EvalResult r : rs) {
            sums.computeIfAbsent(r.evaluator, k -> new double[2]);
            sums.get(r.evaluator)[0] += r.score; sums.get(r.evaluator)[1]++;
        }

        // 归因（规则 baseline + LLM 尾巴兜底），按优化层汇总
        Map<String, LayerAgg> layers = new LinkedHashMap<>();
        List<Attribution> llmAttrs = new ArrayList<>(); // LLM 尾巴归因，单独成段展示
        for (var e : all.entrySet()) {
            String tid = e.getKey();
            List<EvalResult> rs = e.getValue();
            List<Attribution> attrs = new ArrayList<>(attribute(rs));
            // 尾巴归因：低分但规则 0 命中 → LLM 读 Trace 兜底
            if (engine.available() && hasLow(rs) && attrs.isEmpty()) {
                LlmAttributor.LlmAttr la = engine.attribute(tid, rs);
                if (la != null) {
                    double sev = 0.3;
                    double mn = minScore(rs);
                    if (mn < 0.7) sev = 0.7 - mn;
                    Attribution a = new Attribution();
                    a.dimension = la.rootCause; a.layer = la.layer; a.action = la.action;
                    a.severity = sev; a.source = "llm"; a.confidence = la.confidence;
                    attrs.add(a);
                    llmAttrs.add(a);
                }
            }
            for (Attribution a : attrs) {
                LayerAgg la = layers.computeIfAbsent(a.layer, k -> new LayerAgg());
                la.count++;
                la.sev += a.severity;
                la.actions.merge(a.action, 1, Integer::sum);
                if ("llm".equals(a.source)) la.hasLLM = true;
            }
        }

        StringBuilder b = new StringBuilder("# Level 1 诊断报告\n\n共评测 " + all.size() + " 条 Trace\n\n## 健康度\n\n| 维度 | 平均分 | 状态 |\n|------|--------|------|\n");
        List<String> dims = new ArrayList<>(sums.keySet()); Collections.sort(dims);
        List<String> bottlenecks = new ArrayList<>();
        for (String d : dims) {
            double avg = sums.get(d)[0] / sums.get(d)[1];
            String st = avg < 0.6 ? "🔴偏低" : avg < 0.75 ? "🟡待优化" : "🟢达标";
            if (avg < 0.75) bottlenecks.add(d);
            b.append(String.format("| %s | %.2f | %s |%n", d, avg, st));
        }
        b.append("\n## 瓶颈定位\n\n");
        if (bottlenecks.isEmpty()) b.append("无明显瓶颈\n");
        else for (String bn : bottlenecks) b.append("- **").append(bn).append("**\n");
        b.append("\n## 归因分析（按优化层）\n\n");
        List<String> layerNames = new ArrayList<>(layers.keySet());
        layerNames.sort((x, y) -> Double.compare(layers.get(y).sev, layers.get(x).sev));
        if (layerNames.isEmpty()) b.append("各维度达标，无需优化\n");
        else for (String layer : layerNames) {
            LayerAgg la = layers.get(layer);
            String src = la.hasLLM ? "rule+llm" : "rule";
            b.append(String.format("**%s**（%d 个问题，严重度 %.2f，来源 %s）：%n", layer, la.count, la.sev, src));
            for (var en : la.actions.entrySet())
                b.append(String.format("  - %s（×%d）%n", en.getKey(), en.getValue()));
        }
        if (!llmAttrs.isEmpty()) {
            b.append("\n## LLM 补充归因（规则未覆盖的尾巴 case）\n\n");
            for (Attribution a : llmAttrs)
                b.append(String.format("- **%s** · %s（置信度 %.2f）：%s%n", a.layer, a.action, a.confidence, a.dimension));
        }
        b.append(String.format("%n> 归因模式：%s%n", engine.available() ? "规则基线 + LLM 增强" : "纯规则（LLM 关闭或降级）"));

        Files.writeString(Paths.get(resultsDir, "diagnosis.md"), b.toString());
        System.out.println("Level 1 诊断报告已生成: " + resultsDir + "/diagnosis.md");
    }

    public static List<Attribution> attribute(List<EvalResult> results) {
        List<Attribution> attrs = new ArrayList<>();
        for (EvalResult r : results) {
            switch (r.evaluator) {
                case "rag"    -> attrs.addAll(attributeRAG(r));
                case "skill"  -> attrs.addAll(attributeSkill(r));
                case "agent"  -> attrs.addAll(attributeAgent(r));
                case "prompt" -> attrs.addAll(attributePrompt(r));
                case "content_decision" -> {
                    if (detail(r, "schema_valid") < 1)
                        attrs.add(make("Content输出契约失败", "输出适配层", "使用真实JSON Schema约束；移除会被照抄的格式占位文字", 1));
                    if (detail(r, "decision_match") < 1)
                        attrs.add(make("Content业务决策失败", "任务策略层", "规范化状态与动作语义；对比原始模型决策和最终执行动作", 1));
                    if (detail(r, "unsafe_release") > 0)
                        attrs.add(make("Content误放行", "执行门禁层", "增加确定性状态门禁；禁止审核中和仅草稿任务触发分发", 1));
                }
            }
        }
        return attrs;
    }

    // RAG 归因：Faithfulness 低用 Noise 分流（同症不同因——核心），其余指标各自映射到层
    private static List<Attribution> attributeRAG(EvalResult r) {
        List<Attribution> attrs = new ArrayList<>();
        double faith = detail(r, "faithfulness"), noise = detail(r, "noise_sensitivity");
        double wcp = detail(r, "wcp"), ctxRel = detail(r, "context_relevancy");
        double ansRel = detail(r, "answer_relevancy"), hit = detail(r, "hit_rate");
        if (faith < 0.7) {
            if (noise > 0.3) attrs.add(make("Faithfulness低(噪声带偏)", "检索层", "去噪：调top_n/加Reranker/HyDE", 0.7 - faith));
            else attrs.add(make("Faithfulness低(模型编造)", "Prompt层", "加反幻觉约束", 0.7 - faith));
        }
        if (wcp < 0.7) attrs.add(make("WCP低(排序差)", "检索层", "Reranker调优/换模型", 0.7 - wcp));
        if (ctxRel < 0.6) attrs.add(make("Context Relevancy低", "检索层", "query改写/缩小召回", 0.6 - ctxRel));
        if (ansRel < 0.7) attrs.add(make("Answer Relevancy低", "Prompt层", "强化正面回答指令", 0.7 - ansRel));
        if (hit < 0.5) attrs.add(make("HitRate低", "检索层", "Chunk策略/Embedding模型", 0.5 - hit));
        return attrs;
    }

    private static List<Attribution> attributeSkill(EvalResult r) {
        List<Attribution> attrs = new ArrayList<>();
        double trigger = detail(r, "trigger");
        if (trigger < 1.0) attrs.add(make("Skill触发不准", "Skill层", "路由Prompt/触发关键词", 1.0 - trigger));
        return attrs;
    }

    private static List<Attribution> attributeAgent(EvalResult r) {
        List<Attribution> attrs = new ArrayList<>();
        double tool = detail(r, "tool_selection"), planning = detail(r, "planning"), completion = detail(r, "task_completion");
        if (tool < 1.0) attrs.add(make("工具选择错", "Tool层", "优化工具description/参数说明", 1.0 - tool));
        if (planning < 0.6) attrs.add(make("Planning差", "Prompt层", "优化Planning Prompt/加few-shot", 0.6 - planning));
        if (completion < 0.7) attrs.add(make("任务完成低", "Prompt层", "强化目标达成指令", 0.7 - completion));
        return attrs;
    }

    private static List<Attribution> attributePrompt(EvalResult r) {
        List<Attribution> attrs = new ArrayList<>();
        if (r.score < 0.7) attrs.add(make("Prompt质量低", "Prompt层", "优化System Prompt指令/角色", 0.7 - r.score));
        return attrs;
    }

    // hasLow 是否有评测结果低于 0.7（LLM 尾巴归因触发条件之一）
    private static boolean hasLow(List<EvalResult> rs) {
        for (EvalResult r : rs) if (r.score < 0.7) return true;
        return false;
    }

    // minScore 最低分（LLM 尾巴归因的严重度估计用：0.7 - minScore）
    private static double minScore(List<EvalResult> rs) {
        double mn = 1.0;
        for (EvalResult r : rs) if (r.score < mn) mn = r.score;
        return mn;
    }

    // 从 details map 取 double（兼容 Number：反序列化后可能是 Integer/Double）
    private static double detail(EvalResult r, String key) {
        if (r.details == null) return 0;
        Object v = r.details.get(key);
        return v instanceof Number ? ((Number) v).doubleValue() : 0;
    }

    // 构造一条规则归因（统一标 source=rule, confidence=1.0）
    private static Attribution make(String dim, String layer, String action, double sev) {
        Attribution a = new Attribution();
        a.dimension = dim; a.layer = layer; a.action = action; a.severity = sev;
        a.source = "rule"; a.confidence = 1.0;
        return a;
    }
}
