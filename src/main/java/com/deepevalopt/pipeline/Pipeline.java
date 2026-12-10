package com.deepevalopt.pipeline;

import com.deepevalopt.config.Config;
import com.deepevalopt.evaluator.*;
import com.deepevalopt.sampleapp.SampleApp;
import com.deepevalopt.trace.Trace;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.File;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;

/**
 * 评测编排：读 traces + 并发跑评测器 + 出报告。
 * <p>
 * 编排模型：一个 Trace 过多个评测器工位（两层循环）；多条 Trace 并发（线程池限流）。
 * 输出 report.md（给人看）+ eval_results.json（给 Stage 3 归因引擎读，含 details）。
 */
public class Pipeline {
    private static final ObjectMapper M = new ObjectMapper();

    public static void run(Registry reg, Config cfg) throws Exception {
        List<TestCase> cases = loadDataset(cfg.eval.dataset);
        Map<String, TestCase> byId = new HashMap<>();
        for (TestCase tc : cases) byId.put(tc.id, tc);

        List<Trace> traces = new ArrayList<>();
        try (var stream = Files.list(Paths.get(cfg.eval.traces_dir))) {
            stream.filter(p -> p.toString().endsWith(".json")).forEach(p -> {
                try { traces.add(Trace.load(p.toString())); } catch (Exception e) {}
            });
        }
        if (traces.isEmpty()) { System.out.println("traces/ 下没有 Trace，请先 record"); return; }

        Collection<Evaluator> evaluators = reg.all();
        int concurrency = cfg.eval.concurrency > 0 ? cfg.eval.concurrency : 3;
        System.out.printf("并发评测 %d 条 Trace（并发度 %d）...%n", traces.size(), concurrency);

        // 并发三件套：
        //   - ExecutorService（固定线程池）：限并发度，避免压垮本地 Ollama
        //   - ConcurrentHashMap：线程安全的结果收集（多线程同时 put）
        //   - CountDownLatch：主线程等所有 Trace 评测完，再汇总报告
        ExecutorService pool = Executors.newFixedThreadPool(concurrency);
        Map<String, List<EvalResult>> allResults = new ConcurrentHashMap<>();
        CountDownLatch latch = new CountDownLatch(traces.size());

        for (Trace t : traces) {
            pool.submit(() -> {
                try {
                    TestCase tc = byId.getOrDefault(t.trace_id, new TestCase());
                    EvalInput in = new EvalInput(t, tc);
                    List<EvalResult> rs = new ArrayList<>();
                    for (Evaluator e : evaluators) {
                        try { rs.add(e.evaluate(in)); }
                        catch (Exception ex) { System.out.printf("评测失败 [%s] %s: %s%n", t.trace_id, e.name(), ex.getMessage()); }
                    }
                    allResults.put(t.trace_id, rs);
                } finally { latch.countDown(); }
            });
        }
        latch.await(30, TimeUnit.MINUTES);
        pool.shutdown();

        // 按 trace_id 排序输出。ConcurrentHashMap 遍历顺序不定，必须排序保证输出稳定。
        List<String> tids = new ArrayList<>(allResults.keySet()); Collections.sort(tids);
        for (String tid : tids)
            for (EvalResult r : allResults.get(tid))
                System.out.printf("[%s] %s = %.2f%n", tid, r.evaluator, r.score);

        writeReport(allResults, cfg.eval.results_dir);
        new File(cfg.eval.results_dir).mkdirs();
        M.writerWithDefaultPrettyPrinter().writeValue(new File(cfg.eval.results_dir, "eval_results.json"), allResults);
    }

    public static void runAllEvaluators(Config cfg) throws Exception {
        Registry reg = new Registry();
        reg.register(new PromptEvaluator(cfg));
        reg.register(new RAGEvaluator(cfg));
        reg.register(new SkillEvaluator(cfg));
        reg.register(new AgentEvaluator(cfg));
        run(reg, cfg);
    }

    /**
     * 多模型对比：遍历 {@code cfg.models}，每个模型独立 record + eval（目录加模型名后缀隔离），
     * 汇总各维度平均分成对比表 compare.md。
     */
    public static void runCompare(Config cfg) throws Exception {
        if (cfg.models == null || cfg.models.isEmpty()) { System.out.println("未配置 models"); return; }
        var cases = loadDataset(cfg.eval.dataset);
        String origT = cfg.eval.traces_dir, origR = cfg.eval.results_dir;
        Map<String, Map<String, Double>> all = new LinkedHashMap<>();
        for (String model : cfg.models) {
            System.out.println("\n===== 模型: " + model + " =====");
            cfg.judge.model = model;
            String safe = model.replace(":", "_").replace("/", "_");
            cfg.eval.traces_dir = origT + "_" + safe;
            cfg.eval.results_dir = origR + "_" + safe;
            new SampleApp(cfg).recordDataset(cases);
            runAllEvaluators(cfg);
            all.put(model, parseAvg(cfg.eval.results_dir + "/report.md"));
        }
        Set<String> cols = new TreeSet<>();
        for (var m : all.values()) cols.addAll(m.keySet());
        StringBuilder b = new StringBuilder("# 多模型对比\n\n| 模型 |");
        for (String c : cols) b.append(" ").append(c).append(" |");
        b.append("\n|------|").append("------|".repeat(cols.size())).append("\n");
        for (var e : all.entrySet()) {
            b.append("| ").append(e.getKey()).append(" |");
            for (String c : cols) b.append(String.format(" %.2f |", e.getValue().getOrDefault(c, 0.0)));
            b.append("\n");
        }
        new File(origR).mkdirs();
        Files.writeString(Paths.get(origR, "compare.md"), b.toString());
        System.out.println("\n" + b + "\n对比表已生成: " + origR + "/compare.md");
    }

    /**
     * 闭环对比：Round 1 缺陷配置（关 Reranker + 缺反幻觉约束）vs Round 2 优化配置，
     * 两轮独立 record + eval（目录加 _r1/_r2 后缀隔离），复测对比证明优化有效，输出 loop_compare.md。
     */
    public static void runLoop(Config cfg) throws Exception {
        var cases = loadDataset(cfg.eval.dataset);
        String origT = cfg.eval.traces_dir, origR = cfg.eval.results_dir;
        System.out.println("===== Round 1: 缺陷配置 =====");
        cfg.sampleapp.use_reranker = false;
        cfg.sampleapp.full_prompt = false;
        cfg.eval.traces_dir = origT + "_r1";
        cfg.eval.results_dir = origR + "_r1";
        new SampleApp(cfg).recordDataset(cases);
        runAllEvaluators(cfg);
        var r1 = parseAvg(cfg.eval.results_dir + "/report.md");
        System.out.println("\n===== Round 2: 优化配置 =====");
        cfg.sampleapp.use_reranker = true;
        cfg.sampleapp.full_prompt = true;
        cfg.eval.traces_dir = origT + "_r2";
        cfg.eval.results_dir = origR + "_r2";
        new SampleApp(cfg).recordDataset(cases);
        runAllEvaluators(cfg);
        var r2 = parseAvg(cfg.eval.results_dir + "/report.md");
        Set<String> dims = new TreeSet<>();
        dims.addAll(r1.keySet());
        dims.addAll(r2.keySet());
        StringBuilder b = new StringBuilder("# 闭环对比\n\n| 维度 | Round1(缺陷) | Round2(优化) | 变化 |\n|------|-------------|-------------|------|\n");
        int imp = 0;
        for (String d : dims) {
            double bf = r1.getOrDefault(d, 0.0), af = r2.getOrDefault(d, 0.0), ch = af - bf;
            String ic = ch > 0.01 ? "↑" : ch < -0.01 ? "↓" : "→";
            if (ch > 0.01) imp++;
            b.append(String.format("| %s | %.2f | %.2f | %+.2f %s |%n", d, bf, af, ch, ic));
        }
        b.append(String.format("%n**%d/%d 个维度提升**%n", imp, dims.size()));
        new File(origR).mkdirs();
        Files.writeString(Paths.get(origR, "loop_compare.md"), b.toString());
        System.out.println("\n" + b + "\n闭环对比表已生成: " + origR + "/loop_compare.md");
    }

    public static List<TestCase> loadDataset(String path) throws Exception {
        return M.readValue(new File(path), new TypeReference<List<TestCase>>() {});
    }

    public static Map<String, Double> parseAvg(String path) throws Exception {
        Map<String, Double> avg = new HashMap<>();
        boolean inAvg = false;
        for (String line : Files.readAllLines(Paths.get(path))) {
            if (line.contains("维度平均分")) { inAvg = true; continue; }
            if (!inAvg || !line.startsWith("|")) continue;
            String[] parts = line.split("\\|");
            if (parts.length < 3) continue;
            String name = parts[1].trim();
            if (name.isEmpty() || name.equals("评测器") || name.contains("---") || name.contains("Trace")) continue;
            try { avg.put(name, Double.parseDouble(parts[2].trim())); } catch (Exception e) {}
        }
        return avg;
    }

    private static void writeReport(Map<String, List<EvalResult>> all, String dir) throws Exception {
        Map<String, double[]> sums = new HashMap<>();
        for (var rs : all.values()) for (EvalResult r : rs) {
            sums.computeIfAbsent(r.evaluator, k -> new double[2]);
            sums.get(r.evaluator)[0] += r.score; sums.get(r.evaluator)[1]++;
        }
        StringBuilder b = new StringBuilder("# DeepEvalOpt 评测报告\n\n共评测 " + all.size() + " 条 Trace\n\n## 维度平均分\n\n| 评测器 | 平均分 |\n|--------|--------|\n");
        List<String> names = new ArrayList<>(sums.keySet()); Collections.sort(names);
        for (String n : names) { double[] s = sums.get(n); b.append(String.format("| %s | %.2f |%n", n, s[0]/s[1])); }
        b.append("\n## 逐条明细\n\n| Trace | 评测器 | 分数 | 理由 |\n|-------|--------|------|------|\n");
        List<String> tids = new ArrayList<>(all.keySet()); Collections.sort(tids);
        for (String tid : tids) for (EvalResult r : all.get(tid))
            b.append(String.format("| %s | %s | %.2f | %s |%n", tid, r.evaluator, r.score, r.reason != null ? r.reason : ""));
        new File(dir).mkdirs();
        Files.writeString(Paths.get(dir, "report.md"), b.toString());
        System.out.println("报告已生成: " + dir + "/report.md");
    }
}
