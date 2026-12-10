package com.deepevalopt.evaluator;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;

/** 测试集一条用例（eval_set.json） */
public class TestCase {
    public String id, question;
    @JsonProperty("expected_answer") public String expectedAnswer;
    @JsonProperty("source_doc") public String sourceDoc;
    @JsonProperty("skill_expected") public String skillExpected;
    @JsonProperty("tool_expected") public String toolExpected;
    public List<String> context;
}
