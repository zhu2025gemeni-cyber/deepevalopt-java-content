package com.deepevalopt.trace;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import java.io.File;
import java.util.ArrayList;
import java.util.List;

/** Trace 记录一次回答过程（黑匣子） */
public class Trace {
    private static final ObjectMapper M = new ObjectMapper().enable(SerializationFeature.INDENT_OUTPUT);

    public String trace_id, app_name, question, system_prompt, final_answer;
    public List<Step> steps = new ArrayList<>();
    public int total_tokens;
    public long latency_ms;

    public void addStep(Step s) { steps.add(s); }

    public void save(String dir) throws Exception {
        new File(dir).mkdirs();
        M.writeValue(new File(dir, trace_id + ".json"), this);
    }

    public static Trace load(String path) throws Exception {
        return M.readValue(new File(path), Trace.class);
    }

    public static class Step {
        public String type, tool, query, skill_name, prompt_added;
        public Object args, result;
        public List<String> retrieval_ids;
        public boolean success;
        public int input_tokens, output_tokens;
        public Step() {}
        public Step(String type) { this.type = type; }
    }
}
