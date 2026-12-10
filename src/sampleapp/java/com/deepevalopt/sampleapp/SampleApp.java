package com.deepevalopt.sampleapp;

import com.deepevalopt.config.Config;
import com.deepevalopt.evaluator.TestCase;
import com.deepevalopt.trace.Trace;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.*;

import java.net.URI;
import java.net.http.*;
import java.util.*;

/**
 * 被测应用：电商客服，含检索/工具/Skill，全程录 Trace。
 * <p>
 * 定位（重要）：
 * <ul>
 *   <li>项目自带的"现成被测应用"，一次开发到位，学员不改它。</li>
 *   <li>和评测框架（com.deepevalopt 各包）物理隔离：框架是裁判，这里是运动员。</li>
 *   <li>功能丰富度（4 Skill/3 工具/检索）服务于评测需求——让 Skill 触发、工具选择、检索排序都有区分度。</li>
 *   <li>两个"缺陷开关"（useReranker/fullPrompt）故意制造低分场景，
 *       供 Stage 3 闭环演示"评测→诊断→优化→复测"用（详见 ch10 §10.7）。</li>
 * </ul>
 */
public class SampleApp {
    private static final ObjectMapper M = new ObjectMapper();
    private final HttpClient client = HttpClient.newHttpClient();
    private final Config cfg;
    private final String chatModel, embedModel;
    private final boolean useReranker, fullPrompt;
    private final List<double[]> kbEmbeddings = new ArrayList<>();

    static class KbItem { String id, text; KbItem(String i, String t) { id=i; text=t; } }
    /** 内嵌知识库（10 段）。每段带 ID（k001-k010）：检索命中记进 Trace 的 retrieval_ids，
     *  Stage 2 的 HitRate/WCP 才能算"命中的是不是期望的那段"。 */
    static final KbItem[] KB = {
        new KbItem("k001","退货政策：商品签收后7天内可申请退货，需保持商品完好。退货在'我的订单'提交申请。"),
        new KbItem("k002","退货条件：商品需未使用、包装完整。贴身衣物、定制商品不支持退货。"),
        new KbItem("k003","退货运费：质量问题退货运费由商家承担；个人原因退货运费由买家承担。"),
        new KbItem("k004","物流配送：默认顺丰，下单后48小时内发货，一般3-5个工作日送达。"),
        new KbItem("k005","物流查询：'我的订单'可查物流状态，支持顺丰、中通、圆通。"),
        new KbItem("k006","商品质量问题：签收后7天内联系客服，可退换。"),
        new KbItem("k007","七天无理由：支持七天无理由退货，商品需保持完好不影响二次销售。"),
        new KbItem("k008","退款：退货验收通过后，3-7个工作日原路退回。"),
        new KbItem("k009","保修：电子产品保修1年，其他商品3个月，凭发票保修。"),
        new KbItem("k010","发票：下单时填发票信息，电子发票发货后发到邮箱。"),
    };
    static final String BASE = "你是客服。回答用户问题。";
    static final String FULL = "你是一位专业电商客服，负责回答用户关于退货、物流、商品的问题。\n"
            + "请基于提供的参考资料回答，尽量详细完整地覆盖资料中的相关信息。\n"
            + "注意：不要编造资料中没有的具体数字（如天数、费用），如果资料中没有相关信息，请如实说明。\n"
            + "回答要准确、详细、态度友好。";

    public SampleApp(Config cfg) {
        this.cfg = cfg;
        this.chatModel = cfg.judge.model;
        this.embedModel = cfg.sampleapp.embed_model;
        this.useReranker = cfg.sampleapp.use_reranker;
        this.fullPrompt = cfg.sampleapp.full_prompt;
        // 预计算知识库 embedding 并缓存：检索时只需 embed query，再和缓存向量算余弦，避免重复计算。
        try {
            String[] texts = new String[KB.length];
            for (int i = 0; i < KB.length; i++) texts[i] = KB[i].text;
            double[][] embs = embed(texts);
            if (embs != null) for (double[] e : embs) kbEmbeddings.add(e);
        } catch (Exception e) { System.out.println("⚠️ 知识库 embedding 失败: " + e.getMessage()); }
    }

    /**
     * 回答一个问题，全程录 Trace（Skill 路由→检索→工具→LLM）。
     * 4 步每步 addStep 记进 Trace，对应不同评测器：
     *   ① skill_matched→Stage2 Skill；② retrieval→Stage2 RAG(HitRate/WCP)；
     *   ③ plan+tool_call→Stage2 Agent；④ llm_call→Stage1 Prompt + Stage2 Faithfulness
     */
    public Trace answer(String traceID, String question) throws Exception {
        String prompt = fullPrompt ? FULL : BASE;
        Trace t = new Trace();
        t.trace_id = traceID; t.app_name = "DeepEvalOpt Sample App";
        t.question = question; t.system_prompt = prompt;
        long start = System.currentTimeMillis();

        // Skill 路由
        String[] skill = matchSkill(question);
        if (skill != null) {
            Trace.Step ss = new Trace.Step("skill_matched");
            ss.skill_name = skill[0]; ss.prompt_added = skill[1];
            t.addStep(ss); prompt += "\n" + skill[1];
        }
        // 检索
        String[][] rr = retrieve(question);
        List<String> results = new ArrayList<>(Arrays.asList(rr[0]));
        List<String> ids = new ArrayList<>(Arrays.asList(rr[1]));
        Trace.Step rs = new Trace.Step("retrieval");
        rs.query = question; rs.result = results; rs.retrieval_ids = ids;
        t.addStep(rs);
        // 工具
        String tool = selectTool(question);
        if (tool != null) {
            Trace.Step ps = new Trace.Step("plan");
            ps.result = "先" + tool + "，再结合知识库回答";
            t.addStep(ps);
            String tr = callTool(tool);
            Trace.Step ts = new Trace.Step("tool_call");
            ts.tool = tool; ts.result = tr; ts.success = true;
            t.addStep(ts); results.add(tr);
        }
        // LLM
        String context = String.join("\n", results);
        String answer = chatCompletion(prompt, "参考资料：\n" + context + "\n\n用户问题：" + question);
        Trace.Step ls = new Trace.Step("llm_call");
        t.addStep(ls);
        t.final_answer = answer;
        t.latency_ms = System.currentTimeMillis() - start;
        return t;
    }

    public void recordDataset(List<TestCase> cases) throws Exception {
        for (TestCase tc : cases) {
            try {
                Trace t = answer(tc.id, tc.question);
                t.save(cfg.eval.traces_dir);
                System.out.println("已录制 " + tc.id + "（" + t.latency_ms + "ms）");
            } catch (Exception e) { System.out.println("录制失败 " + tc.id + ": " + e.getMessage()); }
        }
    }

    // ===== chat / embed（HttpClient） =====
    private String chatCompletion(String system, String user) throws Exception {
        ObjectNode req = M.createObjectNode();
        req.put("model", chatModel);
        ArrayNode msgs = req.putArray("messages");
        msgs.addObject().put("role","system").put("content",system);
        msgs.addObject().put("role","user").put("content",user);
        HttpResponse<String> resp = client.send(httpReq(cfg.judge.base_url + "/chat/completions", req), HttpResponse.BodyHandlers.ofString());
        return M.readTree(resp.body()).path("choices").get(0).path("message").path("content").asText();
    }

    private double[][] embed(String[] texts) throws Exception {
        ObjectNode req = M.createObjectNode();
        req.put("model", embedModel);
        ArrayNode arr = req.putArray("input");
        for (String t : texts) arr.add(t);
        HttpResponse<String> resp = client.send(httpReq(cfg.judge.base_url + "/embeddings", req), HttpResponse.BodyHandlers.ofString());
        JsonNode data = M.readTree(resp.body()).path("data");
        double[][] out = new double[data.size()][];
        for (int i = 0; i < data.size(); i++) {
            JsonNode vec = data.get(i).path("embedding");
            out[i] = new double[vec.size()];
            for (int j = 0; j < vec.size(); j++) out[i][j] = vec.get(j).asDouble();
        }
        return out;
    }

    private HttpRequest httpReq(String url, ObjectNode req) throws Exception {
        return HttpRequest.newBuilder()
                .uri(URI.create(url))
                .header("Content-Type","application/json")
                .header("Authorization","Bearer "+cfg.judge.api_key)
                .POST(HttpRequest.BodyPublishers.ofString(M.writeValueAsString(req)))
                .build();
    }

    // ===== 检索 =====
    private String[][] retrieve(String query) throws Exception {
        if (kbEmbeddings.isEmpty()) return new String[][]{new String[]{}, new String[]{}};
        double[][] qv = embed(new String[]{query});
        if (qv == null || qv.length == 0) return new String[][]{new String[]{}, new String[]{}};
        int n = kbEmbeddings.size();
        double[] scores = new double[n]; int[] idx = new int[n];
        for (int i = 0; i < n; i++) { scores[i] = cosine(qv[0], kbEmbeddings.get(i)); idx[i] = i; }
        // 排序（降序）
        for (int i = 0; i < n-1; i++) for (int j = i+1; j < n; j++) if (scores[j] > scores[idx[i]]) { int t = idx[i]; idx[i] = idx[j]; idx[j] = t; }
        int topK = useReranker ? 4 : 5;  // 缺陷配置：关掉 reranker→多取噪声段（topK 5），供 Stage2 Noise Sensitivity 抓、Stage3 修复
        if (topK > n) topK = n;
        String[] texts = new String[topK], ids = new String[topK];
        for (int i = 0; i < topK; i++) { texts[i] = KB[idx[i]].text; ids[i] = KB[idx[i]].id; }
        return new String[][]{texts, ids};
    }

    /** 余弦相似度。10 段知识库暴力算够用，无需向量库；na/nb==0 返回 0 防除零 */
    private static double cosine(double[] a, double[] b) {
        if (a.length != b.length) return 0;
        double dot=0, na=0, nb=0;
        for (int i=0; i<a.length; i++) { dot += a[i]*b[i]; na += a[i]*a[i]; nb += b[i]*b[i]; }
        return (na==0||nb==0) ? 0 : dot/(Math.sqrt(na)*Math.sqrt(nb));
    }

    // ===== 工具（3个） =====
    /** 按关键词选工具。纯规则模拟（不调 LLM），够 Stage 2 Agent 评测器评"该不该调工具" */
    private static String selectTool(String q) {
        for (String kw : new String[]{"库存","有货","现货","还有"}) if (q.contains(kw)) return "查询库存";
        if (q.contains("订单")) return "查询订单状态";
        for (String kw : new String[]{"物流","快递","配送","到哪","到货"}) if (q.contains(kw)) return "查询物流详情";
        return null;
    }
    /** 模拟工具执行（写死结果）。真接 API 时换成 HTTP 调用，Trace 录制逻辑不变 */
    private static String callTool(String tool) {
        return switch (tool) {
            case "查询库存" -> "【工具结果】商品库存：还有 15 件现货";
            case "查询订单状态" -> "【工具结果】订单状态：已发货，预计明天送达";
            case "查询物流详情" -> "【工具结果】物流详情：顺丰快递，已到达本地分拣中心，预计今天派送";
            default -> "";
        };
    }

    // ===== Skill 路由（4个，按优先级） =====
    private static final String[][] SKILLS = {
        {"投诉处理","当用户投诉或提及法律维权时：先诚恳致歉，记录问题，承诺24小时内跟进处理。"},
        {"售后咨询","当用户咨询退换货/售后/质量问题时：基于退货政策解答，说明条件和流程。"},
        {"技术支持","当用户询问产品使用/操作/故障时：提供清晰的使用指引或排查步骤。"},
        {"优惠活动","当用户询问优惠/促销时：介绍当前活动和优惠政策。"},
    };
    private static final String[][] SKILL_KEYWORDS = {
        {"投诉","差评","起诉","法律","维权","12315","曝光","举报"},
        {"退","换货","换","售后","瑕疵","坏了","质量问题","损坏","维修"},
        {"怎么用","不会用","操作","安装","使用方法","故障","说明书","设置"},
        {"优惠","折扣","促销","满减","活动","券","便宜","红包"},
    };
    /** 按优先级匹配第一个命中的 Skill。顺序即优先级（投诉>售后>技术>优惠）：
     *  "退货质量问题要投诉"应命中"投诉处理"而非"售后咨询"，给 Skill 评测器制造区分度。 */
    private static String[] matchSkill(String q) {
        for (int i = 0; i < SKILL_KEYWORDS.length; i++)
            for (String kw : SKILL_KEYWORDS[i])
                if (q.contains(kw)) return SKILLS[i];
        return null;
    }
}
