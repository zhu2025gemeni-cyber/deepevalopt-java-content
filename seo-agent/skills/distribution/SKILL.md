---
name: seo-content-distribution
description: Prepare one canonical article for Juejin-first review and freeze it before serial distribution.
---

# 首审与分发准备

1. 读取当前 `master.md`、素材和所属版本的审核状态，按需打开 [平台适配约定](references/adapter-contract.md)。
2. 母稿先走掘金首审；待审或无法确认时暂停，驳回时返回写作环节。
3. 审核通过且已核对公开正文与当前母稿时，冻结正文，再逐个平台准备材料。分发层只调整各端必需的容器格式和已获允许的结尾。
4. [准备脚本](../../scripts/prepare_juejin_post.py)只生成本地文件；[回执工具](../../scripts/record_juejin_result.py)只校验操作者给定的信息，不自己查验线上状态。受控队列见[状态说明](references/state-machine.md)和[数据契约](references/campaign-schema.md)。
