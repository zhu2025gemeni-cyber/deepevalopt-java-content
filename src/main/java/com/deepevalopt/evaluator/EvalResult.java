package com.deepevalopt.evaluator;

import java.util.Map;

public class EvalResult {
    public String evaluator;
    public double score;
    public String reason;
    public Map<String, Object> details;

    public EvalResult() {}
    public EvalResult(String e, double s, String r) { evaluator = e; score = s; reason = r; }
}
