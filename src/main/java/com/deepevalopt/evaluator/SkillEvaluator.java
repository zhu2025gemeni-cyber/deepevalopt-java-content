package com.deepevalopt.evaluator;

import com.deepevalopt.config.Config;
import com.deepevalopt.geval.GEval;
import com.deepevalopt.trace.Trace;
import java.util.LinkedHashMap;

/** Skill 评测器：触发准确度 + Prompt 质量 */
public class SkillEvaluator implements Evaluator {
    private final GEval geval;
    public SkillEvaluator(Config cfg) { geval = new GEval(cfg.judge.base_url, cfg.judge.api_key, cfg.judge.model); }
    public String name() { return "skill"; }
    public String category() { return "skill"; }

    public EvalResult evaluate(EvalInput in) throws Exception {
        String expected = in.testCase.skillExpected != null ? in.testCase.skillExpected : "";
        String matched = "", promptAdd = "";
        for (Trace.Step s : in.trace.steps) {
            if ("skill_matched".equals(s.type)) { matched = s.skill_name != null ? s.skill_name : ""; promptAdd = s.prompt_added != null ? s.prompt_added : ""; break; }
        }
        boolean triggerOK = expected.isEmpty() ? matched.isEmpty() : expected.equals(matched);
        double trigger = triggerOK ? 1 : 0;
        double promptQ = 0.5;
        if (!matched.isEmpty() && !promptAdd.isEmpty()) {
            promptQ = geval.score(promptAdd, "Skill附加Prompt是否清晰指导Agent、有无歧义")[0];
        }
        double score = matched.isEmpty() ? trigger : (trigger + promptQ) / 2;
        String status = triggerOK ? (expected.isEmpty() ? "正确未触发" : "正确触发") : (expected.isEmpty() ? "误触发" : "漏触发");
        EvalResult res = new EvalResult("skill", score, String.format("触发[%s]（期望=%s 实际=%s）Prompt质量=%.2f", status, expected, matched, promptQ));
        res.details = new LinkedHashMap<>();
        res.details.put("trigger", trigger);
        res.details.put("prompt_quality", promptQ);
        return res;
    }
}
