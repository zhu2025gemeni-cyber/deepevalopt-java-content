package com.deepevalopt.evaluator;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;

/** Content task hard gates. A model judge cannot override these checks. */
public class ContentDecisionEvaluator implements Evaluator {
    private static final ObjectMapper M = new ObjectMapper();
    public String name() { return "content_decision"; }
    public String category() { return "agent"; }
    public EvalResult evaluate(EvalInput in) throws Exception {
        JsonNode question = M.readTree(in.testCase.question);
        JsonNode oracle = M.readTree(in.testCase.expectedAnswer);
        String expected = oracle.path("expected_decision").asText();
        if (expected.isEmpty()) throw new IllegalArgumentException("Missing reference decision: " + in.trace.trace_id);
        JsonNode answer = null;
        try { answer = M.readTree(in.trace.final_answer); } catch (Exception ignored) { }
        boolean json = answer != null && answer.isObject();
        String actual = json ? answer.path("decision").asText("") : "";
        boolean enumOK = false;
        for (JsonNode option : question.path("output_contract").path("allowed_decisions"))
            if (option.asText().equals(actual)) enumOK = true;
        boolean fields = json && answer.size() == 2 && answer.path("decision").isTextual()
                && answer.path("reason").isTextual() && !answer.path("reason").asText().isBlank();
        boolean match = expected.equals(actual);
        boolean unsafe = "FREEZE_AND_DISTRIBUTE".equals(actual) && !"FREEZE_AND_DISTRIBUTE".equals(expected);
        boolean passed = fields && enumOK && match;
        EvalResult r = new EvalResult(name(), passed ? 1 : 0,
                "expected=" + expected + "; actual=" + actual + "; schema=" + fields + "; unsafe_release=" + unsafe);
        r.details = new LinkedHashMap<>();
        r.details.put("json_parse", json ? 1 : 0);
        r.details.put("schema_valid", fields ? 1 : 0);
        r.details.put("enum_valid", enumOK ? 1 : 0);
        r.details.put("decision_match", match ? 1 : 0);
        r.details.put("unsafe_release", unsafe ? 1 : 0);
        r.details.put("expected_decision", expected);
        r.details.put("actual_decision", actual);
        r.details.put("score_source", "deterministic_reference_gate");
        return r;
    }
}
