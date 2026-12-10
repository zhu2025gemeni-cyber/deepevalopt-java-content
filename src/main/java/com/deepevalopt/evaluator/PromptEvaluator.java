package com.deepevalopt.evaluator;

import com.deepevalopt.config.Config;
import com.deepevalopt.geval.GEval;
import java.util.LinkedHashMap;

/** Prompt 评测器（三指标：指令遵循/角色一致/表达清晰） */
public class PromptEvaluator implements Evaluator {
    private final GEval geval;

    public PromptEvaluator(Config cfg) {
        geval = new GEval(cfg.judge.base_url, cfg.judge.api_key, cfg.judge.model);
    }

    public String name() { return "prompt"; }
    public String category() { return "prompt"; }

    public EvalResult evaluate(EvalInput in) throws Exception {
        var t = in.trace;
        double r1 = geval.score(t.final_answer, "指令遵循度（是否遵循System Prompt指令）")[0];
        double r2 = geval.score(t.final_answer, "角色一致性（是否符合电商客服角色）")[0];
        double r3 = geval.score(t.final_answer, "表达清晰度（是否清晰有条理）")[0];
        double score = (r1 + r2 + r3) / 3.0;
        EvalResult res = new EvalResult("prompt", score,
                String.format("指令=%.2f 角色=%.2f 清晰=%.2f", r1, r2, r3));
        // 填 details 三子分（对齐 Go 版，供 Stage 3 归因/精炼取证据）
        res.details = new LinkedHashMap<>();
        res.details.put("instruction_following", r1);
        res.details.put("role_consistency", r2);
        res.details.put("response_clarity", r3);
        return res;
    }
}
