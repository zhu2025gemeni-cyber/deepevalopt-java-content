package com.deepevalopt.evaluator;

import com.deepevalopt.trace.Trace;

public class EvalInput {
    public Trace trace;
    public TestCase testCase;
    public EvalInput(Trace t, TestCase tc) { trace = t; testCase = tc; }
}
