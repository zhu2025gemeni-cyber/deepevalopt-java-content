package com.deepevalopt.optimize;

import com.deepevalopt.config.Config;
import com.deepevalopt.diagnose.Diagnose;
import com.deepevalopt.diagnose.LlmAttributor;
import com.deepevalopt.evaluator.EvalResult;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.File;
import java.nio.file.*;
import java.util.*;

/**
 * Level 2 优化任务文档生成：归因 → LLM 证据精炼（每任务一次）→ 丰富任务（问题+证据+根因+建议+方向+验证）。
 * <p>
 * 设计原则（重要）：评测平台基于 Trace 评测，<b>不感知被测应用的代码细节</b>（解耦）。
 * 所以任务给出【问题 + 受影响 Trace + 失败模式 + 根因 + 建议 + 优化方向 + 验证方法】，
 * 不给"具体改哪个文件/配置"——那依赖被测内部，由 AI 编码工具读被测代码后补全。
 * <p>
 * Tier 2：根因/建议由 LLM 结合失败 Trace 证据生成（替换写死文案）；LLM 不可用则降级回写死文案。
 */
public class Optimize {

    private static final ObjectMapper M = new ObjectMapper();

    /** 聚合单元：一个"层|动作"对应的所有受影响 trace */
    static class Agg {
        String layer, action, dimension;
        double sev;
        List<String[]> traces = new ArrayList<>();  // {traceID, 缺口}
        // LLM 精炼产物
        String source = "rule";        // rule+llm | rule(degraded) | rule
        String rootCause, recommendation;
        double confidence;
    }

    public static void generateTasks(Config cfg, String appName) throws Exception {
        String resultsDir = cfg.eval.results_dir;
        String tracesDir = cfg.eval.traces_dir;
        var all = M.readValue(new File(resultsDir, "eval_results.json"),
                new TypeReference<Map<String, List<EvalResult>>>() {});

        // 聚合：key="层|动作" → {dimension, 累计缺口, 受影响trace}
        Map<String, Agg> agg = new HashMap<>();
        for (var e : all.entrySet()) {
            for (var a : Diagnose.attribute(e.getValue())) {
                String key = a.layer + "|" + a.action;
                Agg x = agg.computeIfAbsent(key, k -> {
                    Agg ag = new Agg();
                    ag.layer = a.layer; ag.action = a.action; ag.dimension = a.dimension;
                    return ag;
                });
                x.sev += a.severity;
                x.traces.add(new String[]{e.getKey(), String.format("%.2f", a.severity)});
            }
        }
        List<Agg> list = new ArrayList<>(agg.values());
        list.sort((x, y) -> Double.compare(y.sev, x.sev));

        // LLM 引擎（不可用→每任务降级回写死文案）
        LlmAttributor engine = new LlmAttributor(cfg);

        var b = new StringBuilder();
        b.append("---\ndoc_type: optimization_tasks\ntarget_app: ").append(appName)
         .append("\ngenerated_by: DeepEvalOpt\ntotal_tasks: ").append(list.size())
         .append("\nllm_enhanced: ").append(engine.available())
         .append("\n---\n\n# AI 应用优化任务清单\n\n");
        b.append("> 基于评测 Trace + 归因引擎生成。每个任务含【问题 + 受影响 Trace + 失败模式 + 根因 + 建议 + 优化方向 + 验证】。\n");
        b.append("> 根因/建议由 LLM 结合失败 Trace 证据生成（标 来源+置信度）；LLM 不可用时降级为规则兜底文案。\n");
        b.append("> ⚠️ **给 AI 编码工具**：任务说明'什么问题、为什么、往哪改、怎么验证'；\n");
        b.append("> **具体改被测应用的哪个文件/配置/代码，请读取被测应用源码后决定**（评测平台基于 Trace，不感知被测内部实现）。\n\n");

        int id = 1;
        for (var x : list) {
            String[] dr = detail(x.dimension);  // 写死兜底文案 [失败模式, 根因]
            double avgSev = x.sev / x.traces.size();
            String priority = x.sev >= 1.5 ? "高" : x.sev >= 0.8 ? "中" : "低";
            String icon = x.sev >= 1.5 ? "🔴" : x.sev >= 0.8 ? "🟡" : "🟢";

            // 写死兜底（失败模式 + 根因），LLM 成功时根因会被覆盖
            x.rootCause = dr[1];
            x.source = "rule";

            // LLM 证据精炼（每任务一次）：读受影响失败 Trace → 证据化根因+建议
            if (engine.available()) {
                List<LlmAttributor.EvidenceTrace> evs = new ArrayList<>();
                for (int j = 0; j < x.traces.size() && j < 3; j++) {
                    String tid = x.traces.get(j)[0];
                    double sev = Double.parseDouble(x.traces.get(j)[1]);
                    evs.add(LlmAttributor.buildEvidence(tracesDir, tid, all.get(tid), sev));
                }
                LlmAttributor.LlmRefine r = engine.refine(x.layer, x.action, x.dimension, evs);
                if (r != null) {
                    x.rootCause = r.rootCause;
                    x.recommendation = r.recommendation;
                    x.confidence = r.confidence;
                    x.source = "rule+llm";
                } else {
                    x.source = "rule(degraded)";
                }
            }

            b.append(String.format("## %s %s优先级%n%n### Task %d: %s（%s）%n%n", icon, priority, id++, x.action, x.layer));
            b.append(String.format("- **问题**：%s，平均缺口 %.2f（低于达标线的程度）%n", x.dimension, avgSev));

            // 受影响 Trace（ID + 缺口，最多 5 个）
            b.append("- **受影响 Trace**：");
            int n = Math.min(x.traces.size(), 5);
            for (int i = 0; i < n; i++) {
                b.append(x.traces.get(i)[0]).append("(缺口").append(x.traces.get(i)[1]).append(") ");
            }
            if (x.traces.size() > 5) b.append("... 共 ").append(x.traces.size()).append(" 条");
            b.append(String.format("%n"));

            b.append(String.format("- **失败模式**：%s%n", dr[0]));
            switch (x.source) {
                case "rule+llm" -> {
                    b.append(String.format("- **根因（LLM 证据）**：%s（置信度 %.2f，来源 rule+llm）%n", x.rootCause, x.confidence));
                    b.append(String.format("- **建议（LLM）**：%s%n", x.recommendation));
                }
                case "rule(degraded)" -> b.append(String.format("- **根因**：%s（降级：该任务 LLM 调用失败，规则兜底）%n", x.rootCause));
                default -> b.append(String.format("- **根因**：%s（规则基线）%n", x.rootCause));
            }
            b.append(String.format("- **优化方向**：%s（通用方向，结合被测代码落地具体改动）%n", x.action));
            b.append("- **预期**：相关维度缺口缩小至达标线内\n");
            if (appName.equals("Conpera Content Offline Tasks"))
                b.append("- **验证**：重新录制真实内容任务Trace，使用 `--content <候选配置>` 执行内容评测；固定数据与Judge，对比content-summary.json。不要运行仍绑定电商Sample App的record/loop。\n");
            else b.append("- **验证**：优化后在 REPL 跑 `eval 2` 重测，对比受影响 Trace 的相关指标；或跑 `loop` 闭环对比\n");
            b.append(String.format("- **影响范围**：仅 %s，不动其他层%n%n", x.layer));
        }

        Files.writeString(Paths.get(resultsDir, "optimization_tasks.md"), b.toString());
        System.out.println("Level 2 优化任务文档已生成: " + resultsDir + "/optimization_tasks.md（" + list.size() + " 个任务）");
    }

    /** dimension → [失败模式, 根因]（写死兜底文案，LLM 不可用时用；基于归因维度，不依赖被测代码） */
    static String[] detail(String dim) {
        if (dim.contains("Content输出契约")) return new String[]{"返回额外字段或照抄格式说明，未满足实际输出契约", "可观察到输出契约违约；提示表达与约束解码是否为原因须通过复测验证"};
        if (dim.contains("Content业务决策")) return new String[]{"动作字段与参考业务规则不符", "可观察到决策错误；状态理解、动作映射和模型能力为待检验假设"};
        if (dim.contains("Content误放行")) return new String[]{"不允许公开分发的输入却返回分发动作", "执行前缺少有效的独立状态门禁或模型决策未受其约束；需要检查执行器"};
        if (dim.contains("噪声带偏")) return new String[]{"回答引入了资料外的信息（unsupported 声明多）", "Noise 占比高，幻觉主要被检索噪声带偏，而非模型纯编造"};
        if (dim.contains("模型编造")) return new String[]{"回答编造了资料里没有的内容", "Noise 占比低但幻觉高，模型纯编造（资料本身干净）"};
        if (dim.contains("WCP")) return new String[]{"相关段没排在检索结果前面", "检索排序质量差，相关段被无关段挤到后面"};
        if (dim.contains("Context Relevancy")) return new String[]{"检索召回含无关段", "召回过宽，混入噪声段"};
        if (dim.contains("Answer Relevancy")) return new String[]{"回答没正面回应问题（答非所问）", "Prompt 没约束'正面回答问题'"};
        if (dim.contains("HitRate")) return new String[]{"检索没召回相关段", "召回不足，embedding 或 chunk 策略问题"};
        if (dim.contains("Skill")) return new String[]{"Skill 路由错误（漏触发/误触发）", "路由规则/关键词不准"};
        if (dim.contains("工具选择")) return new String[]{"Agent 选错工具", "工具选择逻辑/description 不准"};
        if (dim.contains("Planning")) return new String[]{"任务规划不合理", "规划 Prompt 不足"};
        if (dim.contains("任务完成")) return new String[]{"回答没完整解决问题", "Prompt 没约束完整性"};
        if (dim.contains("Prompt")) return new String[]{"Prompt 指令/角色/清晰度不足", "System Prompt 质量（指令/角色/清晰）问题"};
        return new String[]{dim, "详见归因引擎"};
    }
}
