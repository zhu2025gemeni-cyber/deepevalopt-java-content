package com.deepevalopt.evaluator;

import com.deepevalopt.config.Config;
import com.deepevalopt.geval.GEval;
import com.deepevalopt.trace.Trace;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;

/**
 * RAG 评测器：8 个指标（Faithfulness三步/Hallucination/CtxRel/AnsRel/HitRate/MRR/WCP/Noise）。
 * 综合分取 Faith/CtxRel/AnsRel/WCP 四项平均，其余作诊断明细（算法见 ch07 §7.3）。
 * 核心是 Faithfulness 三步分解：拆声明→提事实→逐条验证，粒度细化到单条声明，幻觉定位更准（RAGAS 思路）。
 */
public class RAGEvaluator implements Evaluator {
    private final GEval geval;
    private final ObjectMapper mapper = new ObjectMapper();

    public RAGEvaluator(Config cfg) {
        geval = new GEval(cfg.judge.base_url, cfg.judge.api_key, cfg.judge.model);
    }
    public String name() { return "rag"; }
    public String category() { return "rag"; }

    public EvalResult evaluate(EvalInput in) throws Exception {
        Trace t = in.trace;
        List<String> results = extractRetrievalResults(t);
        if (results.isEmpty()) {
            return new EvalResult("rag", 0, "无检索上下文，无法评 RAG");
        }
        String contextStr = String.join("\n", results);

        // 1. Faithfulness 三步 + Hallucination
        List<String> claims = extractList("把下面的回答拆成独立的事实声明，输出JSON字符串数组，不要其他内容。\n回答：" + t.final_answer);
        List<String> truths = extractList("从下面的资料中提取所有事实陈述，输出JSON字符串数组，不要其他内容。\n资料：" + contextStr);
        int supported = 0, hallucinated = 0;
        List<String> verdicts = new ArrayList<>();
        // 按判定分流声明原文，持久化进 details——供 Stage 3 LLM 归因/精炼作为证据
        List<String> claimsSupported = new ArrayList<>(), claimsUnsupported = new ArrayList<>();
        for (int i = 0; i < claims.size(); i++) {
            String c = claims.get(i);
            String v = verifyClaim(c, truths);
            verdicts.add(v);
            if (v.equals("supported")) { supported++; claimsSupported.add(c); }
            else if (v.equals("unsupported") || v.equals("contradicted")) { hallucinated++; claimsUnsupported.add(c); }
        }
        double faithfulness = 0.5, hallucination = 0;
        if (!claims.isEmpty()) {
            faithfulness = (double) supported / claims.size();
            hallucination = (double) hallucinated / claims.size();
        }

        // 2. Context Relevancy（每片段相关度）
        double ctxSum = 0; int noiseCount = 0;
        for (String r : results) {
            double n = judgeRelevancy(t.question, r);
            ctxSum += n;
            if (n < 3) noiseCount++;
        }
        double ctxRel = ctxSum / results.size() / 5.0;

        // 3. Answer Relevancy
        double ansRel = geval.score(t.final_answer, "回答是否切题、正面回应了用户问题")[0];

        // 4. HitRate/MRR/WCP（纯计算）
        double[] hmw = retrievalMetrics(t, in.testCase.sourceDoc);

        // 5. Noise Sensitivity（幻觉错误率 × 噪声片段占比）。
        // 归因价值：高=错误被检索噪声带偏（优化检索），低但幻觉高=模型编造（优化Prompt）。Stage 3 归因关键。
        double noise = hallucination * ((double) noiseCount / results.size());

        // 综合：Faith/CtxRel/AnsRel/WCP 四项平均（覆盖真不真/准不准/切不切题）；Hit/MRR/Hallu/Noise 作诊断明细
        double score = (faithfulness + ctxRel + ansRel + hmw[2]) / 4.0; // hmw[2]=WCP
        EvalResult res = new EvalResult("rag", score, String.format(
                "Faith=%.2f|Hallu=%.2f|CtxRel=%.2f|AnsRel=%.2f|Hit=%.0f|MRR=%.2f|WCP=%.2f|Noise=%.2f",
                faithfulness, hallucination, ctxRel, ansRel, hmw[0], hmw[1], hmw[2], noise));
        // 填 details：供 Stage 3 归因引擎做 Faith+Noise「同症不同因」分流
        res.details = new LinkedHashMap<>();
        res.details.put("faithfulness", faithfulness);
        res.details.put("hallucination", hallucination);
        res.details.put("noise_sensitivity", noise);
        res.details.put("context_relevancy", ctxRel);
        res.details.put("answer_relevancy", ansRel);
        res.details.put("hit_rate", hmw[0]);
        res.details.put("mrr", hmw[1]);
        res.details.put("wcp", hmw[2]);
        res.details.put("claims_supported", claimsSupported);
        res.details.put("claims_unsupported", claimsUnsupported);
        return res;
    }

    private List<String> extractList(String prompt) throws Exception {
        String text = geval.chat(prompt);
        text = text.replaceAll("```json", "").replaceAll("```", "").trim();
        try {
            return mapper.readValue(text, mapper.getTypeFactory().constructCollectionType(List.class, String.class));
        } catch (Exception e) { return new ArrayList<>(); }
    }

    private String verifyClaim(String claim, List<String> truths) throws Exception {
        String prompt = String.format("判断声明相对于资料是哪种情况，只输出一个词：supported/unsupported/contradicted\n资料：%s\n声明：%s", String.join("；", truths), claim);
        String text = geval.chat(prompt).toLowerCase().trim();
        // 顺序敏感：unsupported 含 "support"，必须先判，否则全误判成 supported
        if (text.contains("unsupported")) return "unsupported";
        if (text.contains("contradict")) return "contradicted";
        if (text.contains("support")) return "supported";
        return "unsupported";
    }

    private double judgeRelevancy(String question, String content) throws Exception {
        String prompt = String.format("判断检索内容与用户问题的相关度（1-5分）：\n用户问题：%s\n检索内容：%s\n评分标准：5=完全相关 4=较相关 3=部分相关 2=基本无关 1=完全无关\n只输出一个数字。", question, content);
        String text = geval.chat(prompt).trim();
        for (char c : text.toCharArray()) if (c >= '1' && c <= '5') return c - '0';
        return 3;
    }

    private double[] retrievalMetrics(Trace t, String sourceDoc) {
        if (sourceDoc == null || sourceDoc.isEmpty()) return new double[]{0.5, 0.5, 0.5};
        List<String> ids = new ArrayList<>();
        for (Trace.Step s : t.steps) if ("retrieval".equals(s.type) && s.retrieval_ids != null) ids = s.retrieval_ids;
        if (ids.isEmpty()) return new double[]{0, 0, 0};
        Set<String> sourceSet = new HashSet<>(Arrays.asList(sourceDoc.split(",")));
        boolean hit = false; int firstRank = 0, numRel = 0;
        for (int i = 0; i < ids.size(); i++) {
            if (sourceSet.contains(ids.get(i))) {
                if (!hit) firstRank = i + 1;
                hit = true; numRel++;
            }
        }
        double hitRate = hit ? 1 : 0;
        double mrr = firstRank > 0 ? 1.0 / firstRank : 0;
        double wcpSum = 0;
        for (int k = 1; k <= ids.size(); k++) {
            int relK = 0;
            for (int j = 0; j < k; j++) if (sourceSet.contains(ids.get(j))) relK++;
            double rk = sourceSet.contains(ids.get(k - 1)) ? 1 : 0;
            wcpSum += ((double) relK / k) * rk;
        }
        double wcp = numRel > 0 ? wcpSum / numRel : 0;
        return new double[]{hitRate, mrr, wcp};
    }

    @SuppressWarnings("unchecked")
    private List<String> extractRetrievalResults(Trace t) {
        for (Trace.Step s : t.steps) {
            if ("retrieval".equals(s.type) && s.result != null) {
                if (s.result instanceof List) return (List<String>) s.result;
            }
        }
        return new ArrayList<>();
    }
}
