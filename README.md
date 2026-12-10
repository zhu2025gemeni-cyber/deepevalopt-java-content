# SEO 内容 Agent × DeepEvalOpt

把搜索需求整理成技术稿，按审核状态决定是否分发，再用离线评测检查 Agent 有没有做错决定。

```mermaid
flowchart LR
    A["选题、来源与素材"] --> B["SEO Agent · 一份母稿"]
    B --> C["本地风险扫描与材料准备"]
    C --> D["首审：等待、退回或通过"]
    D --> E["当前稿件通过后冻结，再准备分发"]
    D -. "用同类决策构造离线样本" .-> F["DeepEvalOpt Java · 动作回放"]
    F --> G["确定性验收与辅助裁判"]
```

| 模块 | 主要职责 |
| --- | --- |
| [SEO 内容 Agent](seo-agent/README.md) | 写作与分发 Skill、掘金首审、素材准备、风险扫描、回执校验和活动队列 |
| [ContentWorkflow](src/main/java/com/deepevalopt/pipeline/ContentWorkflow.java) | 基于 DeepEvalOpt Java 扩展，核对样本与轨迹，组织评测、归因和优化任务 |
| [动作硬门槛](src/main/java/com/deepevalopt/evaluator/ContentDecisionEvaluator.java) · [辅助裁判](src/main/java/com/deepevalopt/evaluator/ContentJudgeEvaluator.java) | 程序检查格式、参考动作与 `unsafe_release`；模型分数经过校准，只做辅助 |

## 快速运行

**SEO Agent**：Python 3.10+；从[合成母稿](seo-agent/examples/master.md)生成本地投稿材料。

```bash
python3 seo-agent/scripts/prepare_juejin_post.py seo-agent/examples/master.md --out-dir output/seo-agent
```

**DeepEvalOpt**：JDK 17+、Maven、Python 3、Ollama。使用[配置模板](config.example.yaml)和[合成样本](examples/cases.json)。

```bash
ollama pull qwen2.5:latest
python3 examples/make_traces.py
mvn compile exec:java -Dexec.args="--content config.example.yaml"
```
