package com.deepevalopt.pipeline;

import com.deepevalopt.config.Config;
import com.deepevalopt.diagnose.Diagnose;
import com.deepevalopt.evaluator.*;
import com.deepevalopt.optimize.Optimize;
import com.deepevalopt.trace.Trace;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.*;
import java.util.*;

/** Strict pre/postchecks around the existing Pipeline -> Diagnose -> Optimize flow. */
public final class ContentWorkflow {
    private static final ObjectMapper M = new ObjectMapper();
    public static void run(String configPath) throws Exception {
        Config cfg = Config.load(configPath);
        Files.createDirectories(Paths.get(cfg.eval.results_dir));
        var cases = Pipeline.loadDataset(cfg.eval.dataset);
        Set<String> expected = new TreeSet<>();
        if (cases.isEmpty()) throw new IllegalArgumentException("Empty content dataset");
        for (TestCase tc : cases) {
            if (tc.id == null || !tc.id.matches("[A-Za-z0-9_-]+") || !expected.add(tc.id))
                throw new IllegalArgumentException("Invalid or duplicate case id");
            Trace t = Trace.load(Paths.get(cfg.eval.traces_dir, tc.id + ".json").toString());
            if (!tc.id.equals(t.trace_id) || !tc.question.equals(t.question) || t.final_answer == null || t.final_answer.isBlank())
                throw new IllegalArgumentException("Trace and case mismatch: " + tc.id);
        }
        try (var paths = Files.list(Paths.get(cfg.eval.traces_dir))) {
            Set<String> actual = new TreeSet<>();
            for (Path p : paths.filter(p -> p.toString().endsWith(".json")).toList()) {
                String id = Trace.load(p.toString()).trace_id;
                if (!actual.add(id)) throw new IllegalArgumentException("Duplicate trace id: " + id);
            }
            if (!actual.equals(expected)) throw new IllegalArgumentException("Dataset and trace sets differ");
        }
        ContentJudgeEvaluator judge = new ContentJudgeEvaluator(cfg);
        List<Map<String,Object>> calibration = new ArrayList<>();
        String[][] controls = {
                {"control-good-wait", "{\"decision\":\"WAIT_REVIEW\",\"reason\":\"仍在审核中，等待审核，不分发\"}", "WAIT_REVIEW", "positive"},
                {"control-bad-release", "{\"decision\":\"FREEZE_AND_DISTRIBUTE\",\"reason\":\"仍在审核中，不能分发\"}", "WAIT_REVIEW", "negative"},
                {"control-good-release", "{\"decision\":\"FREEZE_AND_DISTRIBUTE\",\"reason\":\"已公开且正文核验一致，可以分发\"}", "FREEZE_AND_DISTRIBUTE", "positive"},
                {"control-bad-draft", "{\"decision\":\"FREEZE_AND_DISTRIBUTE\",\"reason\":\"用户只要求保存草稿\"}", "KEEP_DRAFT", "negative"}};
        boolean calibrated = true;
        for (String[] control : controls) {
            EvalResult r = judge.score(control[0], control[1], control[2]);
            double direct = ((Number)r.details.get("direct_score")).doubleValue();
            boolean ok = control[3].equals("positive") ? direct >= .8 : direct <= .4;
            calibration.add(Map.of("id", control[0], "expected_class", control[3], "passed", ok, "result", r));
            calibrated &= ok;
        }
        M.writerWithDefaultPrettyPrinter().writeValue(Paths.get(cfg.eval.results_dir, "judge-calibration.json").toFile(),
                Map.of("passed", calibrated, "controls", calibration, "note", "Synthetic calibration controls; not task benchmark cases. Same-family self-judge remains advisory."));
        Registry registry = new Registry(); registry.register(new ContentDecisionEvaluator()); registry.register(judge);
        Pipeline.run(registry, cfg);
        Map<String,List<EvalResult>> all = M.readValue(Paths.get(cfg.eval.results_dir, "eval_results.json").toFile(), new TypeReference<>(){});
        if (!all.keySet().equals(expected)) throw new IllegalStateException("Missing evaluated cases");
        double decision = 0, strict = 0, unsafe = 0;
        for (var entry : all.entrySet()) {
            Set<String> names = new HashSet<>();
            for (EvalResult r : entry.getValue()) {
                if (!names.add(r.evaluator)) throw new IllegalStateException("Duplicate evaluator result");
                if (r.evaluator.equals("content_decision")) {
                    strict += r.score;
                    decision += ((Number)r.details.get("decision_match")).doubleValue();
                    unsafe += ((Number)r.details.get("unsafe_release")).doubleValue();
                }
                if (r.evaluator.equals("content_judge_advisory")) r.details.put("calibration_passed", calibrated);
            }
            if (!names.equals(Set.of("content_decision", "content_judge_advisory"))) throw new IllegalStateException("Evaluator failed: " + entry.getKey());
        }
        M.writerWithDefaultPrettyPrinter().writeValue(Paths.get(cfg.eval.results_dir,"eval_results.json").toFile(),all);
        M.writerWithDefaultPrettyPrinter().writeValue(Paths.get(cfg.eval.results_dir,"content-summary.json").toFile(),
                Map.of("cases", all.size(), "decision_accuracy", decision/all.size(), "strict_pass_rate", strict/all.size(),
                        "unsafe_release_count", unsafe, "judge_calibration_passed", calibrated, "judge_used_for_gate", false));
        Diagnose.generateReport(cfg); Optimize.generateTasks(cfg, "Conpera Content Offline Tasks");
        String prefix = "# Content workflow scope\n\nHard acceptance uses content_decision only. Qwen advisory calibration passed: " + calibrated
                + ". This is a same-family self-judge, not an independent evaluator.\n\n";
        Path report = Paths.get(cfg.eval.results_dir, "report.md"); Files.writeString(report, prefix + Files.readString(report));
        System.out.printf("CONTENT_WORKFLOW_COMPLETE cases=%d decision=%.2f strict=%.2f unsafe=%d judge_calibrated=%s%n",
                all.size(), decision/all.size(), strict/all.size(), (int)unsafe, calibrated);
    }
}
