package com.deepevalopt;

import com.deepevalopt.config.Config;
import com.deepevalopt.diagnose.Diagnose;
import com.deepevalopt.evaluator.*;
import com.deepevalopt.optimize.Optimize;
import com.deepevalopt.pipeline.Pipeline;
import com.deepevalopt.sampleapp.SampleApp;

import java.util.Scanner;

/**
 * DeepEvalOpt 统一入口 —— 交互式 REPL。
 * <p>
 * {@code mvn exec:java} 启动后进入 {@code deepevalopt>} 提示符，输入命令操作：
 * <pre>
 *   record / eval [1] / compare / diagnose / optimize / loop / config / help / exit
 * </pre>
 * 典型流程：record → eval → diagnose → optimize → loop
 */
public class DeepEvalOptApp {

    public static void main(String[] args) throws Exception {
        if (args.length == 2 && args[0].equals("--content")) {
            com.deepevalopt.pipeline.ContentWorkflow.run(args[1]);
            return;
        }
        String cfgPath = (args.length > 0) ? args[0] : "config/local.yaml";
        banner(cfgPath);

        Scanner sc = new Scanner(System.in);
        while (true) {
            System.out.print("\ndeepevalopt> ");
            if (!sc.hasNextLine()) break;
            String line = sc.nextLine().trim();
            if (line.isEmpty()) continue;
            String[] parts = line.split("\\s+");
            String cmd = parts[0];
            try {
                switch (cmd) {
                    case "help", "?" -> help();
                    case "exit", "quit", "q" -> { System.out.println("再见 👋"); return; }
                    case "config" -> {
                        if (parts.length < 2) { System.out.println("用法: config <配置路径>"); break; }
                        cfgPath = parts[1];
                        Config c = Config.load(cfgPath);
                        System.out.println("✓ 配置切换: " + cfgPath + " | Judge: " + c.judge.model);
                    }
                    case "record" -> {
                        Config cfg = Config.load(cfgPath);
                        var cases = Pipeline.loadDataset(cfg.eval.dataset);
                        System.out.println("▶ 录制 Trace（" + cases.size() + " 条）...");
                        new SampleApp(cfg).recordDataset(cases);
                        System.out.println("✓ 录制完成: " + cfg.eval.traces_dir);
                    }
                    case "eval" -> {
                        Config cfg = Config.load(cfgPath);
                        String stage = parts.length > 1 ? parts[1] : "2";   // 默认 Stage 2（全量评测）
                        if (stage.equals("1")) {
                            System.out.println("▶ Stage 1 评测（仅 Prompt，1 评测器）...");
                            Registry reg = new Registry();
                            reg.register(new PromptEvaluator(cfg));
                            Pipeline.run(reg, cfg);
                        } else {
                            if (!stage.equals("2")) System.out.println("（未知 stage '" + stage + "'，按默认 Stage 2 执行）");
                            System.out.println("▶ Stage 2 评测（全量 4 评测器）...");
                            Pipeline.runAllEvaluators(cfg);
                        }
                        System.out.println("✓ 评测完成，报告: " + cfg.eval.results_dir + "/report.md");
                    }
                    case "compare" -> { Config cfg = Config.load(cfgPath); System.out.println("▶ 多模型对比..."); Pipeline.runCompare(cfg); }
                    case "diagnose" -> { Config cfg = Config.load(cfgPath); System.out.println("▶ 诊断归因..."); Diagnose.generateReport(cfg); }
                    case "optimize" -> { Config cfg = Config.load(cfgPath); System.out.println("▶ 生成优化任务..."); Optimize.generateTasks(cfg, "DeepEvalOpt Sample App"); }
                    case "loop" -> { Config cfg = Config.load(cfgPath); System.out.println("▶ 闭环对比（缺陷 vs 优化）..."); Pipeline.runLoop(cfg); }
                    default -> System.out.println("✗ 未知命令: " + cmd + "（help 查看命令）");
                }
            } catch (Exception e) {
                System.out.println("✗ 执行失败: " + e.getMessage());
            }
        }
    }

    static void banner(String cfgPath) {
        System.out.println("╔════════════════════════════════════════════╗");
        System.out.println("║  DeepEvalOpt · LLM 应用智能评测与优化平台  ║");
        System.out.println("╚════════════════════════════════════════════╝");
        try {
            Config c = Config.load(cfgPath);
            System.out.println("  配置: " + cfgPath + " | Judge: " + c.judge.model + " | 测试集: " + c.eval.dataset);
        } catch (Exception e) {
            System.out.println("  配置加载失败: " + e.getMessage() + "（用 config <路径> 切换）");
        }
        help();
    }

    static void help() {
        System.out.println("命令（典型流程：record → eval → diagnose → optimize → loop）：");
        System.out.println("  record            录制 Trace（Sample App 回答测试集，全程录 Trace）");
        System.out.println("  eval [1|2]        评测（eval 1 = Stage 1 仅 Prompt；eval 2 = Stage 2 全量 4 评测器，默认）");
        System.out.println("  compare           多模型对比（读 config.models 列表）");
        System.out.println("  diagnose          诊断报告（归因引擎，读 eval_results.json）");
        System.out.println("  optimize          优化任务文档（Level 2，AI 可执行）");
        System.out.println("  loop              闭环对比（缺陷配置 vs 优化配置复测）");
        System.out.println("  config <路径>     切换配置文件");
        System.out.println("  help              查看命令");
        System.out.println("  exit              退出");
    }
}
