package com.deepevalopt.config;

import org.yaml.snakeyaml.Yaml;
import java.io.FileInputStream;
import java.util.List;

/** 配置（SnakeYAML 直接反序列化，字段名对应 yaml key） */
public class Config {
    public String mode;
    public Judge judge = new Judge();
    public Eval eval = new Eval();
    public SampleApp sampleapp = new SampleApp();
    public Optimize optimize = new Optimize();
    public List<String> models;

    public static class Judge { public String base_url, api_key, model; }
    public static class Eval { public String dataset, traces_dir, results_dir; public int concurrency; }
    public static class SampleApp { public String embed_model; public boolean use_reranker, full_prompt; }
    public static class Optimize { public Boolean llm_enhance; } // null/缺省=true；Stage 3 LLM 增强

    public static Config load(String path) throws Exception {
        try (FileInputStream in = new FileInputStream(path)) {
            return new Yaml().loadAs(in, Config.class);
        }
    }
}
