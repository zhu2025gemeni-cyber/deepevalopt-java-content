package com.deepevalopt.evaluator;

import com.deepevalopt.config.Config;
import com.deepevalopt.geval.GEval;
import com.deepevalopt.trace.Trace;
import java.util.LinkedHashMap;

/** Agent 行为评测器：Planning + 工具选择 + 任务完成 */
public class AgentEvaluator implements Evaluator {
    private final GEval geval;
    public AgentEvaluator(Config cfg) { geval = new GEval(cfg.judge.base_url, cfg.judge.api_key, cfg.judge.model); }
    public String name() { return "agent"; }
    public String category() { return "agent"; }

    public EvalResult evaluate(EvalInput in) throws Exception {
        Trace t = in.trace;
        String expectedTool = in.testCase.toolExpected != null ? in.testCase.toolExpected : "";
        // Planning
        double planning = 0.5; boolean hasPlan = false;
        for (Trace.Step s : t.steps) {
            if ("plan".equals(s.type) && s.result != null) { hasPlan = true; planning = geval.score(s.result.toString(), "任务规划的完整性/顺序合理性/无冗余步骤")[0]; break; }
        }
        // Tool Selection
        String actualTool = "";
        for (Trace.Step s : t.steps) if ("tool_call".equals(s.type)) { actualTool = s.tool != null ? s.tool : ""; break; }
        boolean toolOK = expectedTool.isEmpty() ? actualTool.isEmpty() : expectedTool.equals(actualTool);
        double tool = toolOK ? 1 : 0;
        // Task Completion
        double completion = geval.score(t.final_answer, "回答是否完整解决了用户的问题")[0];
        double score = (planning + tool + completion) / 3.0;
        EvalResult res = new EvalResult("agent", score, String.format("Planning=%.2f(%s)|工具选择=%.2f(期望=%s实际=%s)|完成度=%.2f", planning, hasPlan ? "有规划" : "无规划", tool, expectedTool, actualTool, completion));
        res.details = new LinkedHashMap<>();
        res.details.put("tool_selection", tool);
        res.details.put("planning", planning);
        res.details.put("task_completion", completion);
        return res;
    }
}
