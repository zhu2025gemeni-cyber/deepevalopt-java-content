package com.deepevalopt.evaluator;

/** 评测器统一接口（对应 Go Evaluator interface） */
public interface Evaluator {
    String name();
    String category(); // prompt | rag | skill | agent
    EvalResult evaluate(EvalInput in) throws Exception;
}
