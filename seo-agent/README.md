# SEO 内容 Agent｜从选题到分发准备

把读者搜索问题变成一份有证据的技术稿，再从同一份母稿生成各渠道的投稿材料。

- **写作**：[写作 Skill](skills/writing/SKILL.md) 组织选题、来源、配图和质量检查，始终维护一份 `master.md`。
- **分发**：[分发 Skill](skills/distribution/SKILL.md) 先走掘金审核。待审或驳回时不向其他渠道分发；通过并核对后冻结正文。
- **本地工具**：[掘金素材准备](scripts/prepare_juejin_post.py)、[CSDN 风险扫描](scripts/csdn_risk_scan.py)、[掘金回执校验](scripts/record_juejin_result.py)、[活动队列](scripts/campaign_queue.py)。这些脚本不会登录或操作投稿页面。

Python 3.10+；活动队列使用文件锁，在 macOS/Linux 运行。用合成母稿体验本地准备：

```bash
python3 seo-agent/scripts/csdn_risk_scan.py seo-agent/examples/master.md
python3 seo-agent/scripts/prepare_juejin_post.py seo-agent/examples/master.md --out-dir output/seo-agent
```

评测对应的动作和输入格式见[仓库首页](../README.md)和[合成评测输入](../examples/cases.json)。
