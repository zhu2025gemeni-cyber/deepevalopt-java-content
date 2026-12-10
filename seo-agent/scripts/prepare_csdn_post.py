#!/usr/bin/env python3
"""Prepare a local Markdown draft for CSDN publishing."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
from pathlib import Path


DROP_SECTIONS = {"发文信息", "备选标题", "发布后记录"}
RISKY_CLAIMS = [
    "百分百不封",
    "100%不封",
    "永久稳定",
    "官方内部渠道",
    "保证收录",
    "无限制",
    "绝对稳定",
    "零风险",
]
POLICY_RISK_RULES = [
    {
        "id": "external_link_or_qr",
        "severity": "block",
        "label": "外链、二维码或联系方式导流",
        "patterns": [
            r"https?://[^\s)）]+",
            r"二维码",
            r"扫码",
            r"微信",
            r"QQ",
            r"Telegram",
            r"(?<![A-Za-z])tg(?![A-Za-z])",
            r"联系客服",
            r"联系我",
        ],
        "suggestion": "删除正文裸链接、二维码和联系方式；必要入口放到平台资料页或发布后再合规处理。",
    },
    {
        "id": "account_trade",
        "severity": "block",
        "label": "账号交易或账号供给",
        "patterns": [
            r"卖账号",
            r"账号资源销售",
            r"账号销售",
            r"成品号",
            r"代开",
            r"号池",
            r"自营号池",
            r"账号供给",
            r"供号",
            r"批量交付",
            r"渠道商",
            r"渠道合作",
            r"合作分销",
        ],
        "suggestion": "公开文章中删除账号交易、号池、代开、成品号、渠道分销等表达。",
    },
    {
        "id": "payment_sales",
        "severity": "review",
        "label": "支付、价格或购买导向",
        "patterns": [
            r"售卖产品",
            r"购买",
            r"下单",
            r"充值",
            r"支付",
            r"价格",
            r"低价",
            r"优惠",
            r"折扣",
            r"套餐",
            r"续费",
            r"售后",
        ],
        "suggestion": "改成中性技术说明；测试稿不要出现交易、价格和购买流程。",
    },
    {
        "id": "product_cta",
        "severity": "review",
        "label": "产品名或强转化表达",
        "patterns": [
            r"Conpera",
            r"控制台入口",
            r"打开控制台",
            r"引导到",
            r"源头",
            r"可做账号",
        ],
        "suggestion": "基线稿不出现品牌和入口；审核稳定后再做轻量品牌露出。",
    },
    {
        "id": "relay_sensitive_context",
        "severity": "review",
        "label": "中转/反代敏感语境",
        "patterns": [
            r"中转",
            r"反代",
            r"代理",
            r"海外支付",
            r"国内调用",
            r"风控",
        ],
        "suggestion": "优先使用 API 网关、转发服务、统一调用入口、稳定性排查等技术中性表达。",
    },
]
DEFAULT_TAGS = ["ClaudeCode", "API检测", "模型调用", "开发工具", "稳定性"]


def slugify(text: str) -> str:
    keep = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip(), flags=re.UNICODE)
    keep = re.sub(r"-+", "-", keep).strip("-")
    if not keep:
        keep = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return keep[:80]


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def first_h1(markdown: str) -> str | None:
    for line in markdown.splitlines():
        if line.startswith("# ") and not line.startswith("## "):
            return line[2:].strip()
    return None


def section_title(line: str) -> str | None:
    m = re.match(r"^(#{2,6})\s+(.+?)\s*$", line)
    return m.group(2).strip() if m else None


def strip_internal_sections(markdown: str) -> str:
    lines = markdown.splitlines()
    out: list[str] = []
    skipping = False
    has_body_section = any(section_title(line) == "正文" for line in lines)
    body_started = not has_body_section
    h1_removed = False

    for line in lines:
        title = section_title(line)
        if title == "正文":
            body_started = True
            skipping = False
            continue
        if title in DROP_SECTIONS:
            skipping = True
            continue
        if title and skipping:
            skipping = False
        if skipping:
            continue
        if not body_started:
            continue
        if not has_body_section and not h1_removed and line.startswith("# "):
            h1_removed = True
            continue
        out.append(line)

    body = "\n".join(out).strip()
    return re.sub(r"\n{3,}", "\n\n", body) + "\n"


def resolve_images(markdown: str, draft_path: Path) -> list[dict]:
    images = []
    for idx, m in enumerate(re.finditer(r"!\[([^\]]*)\]\(([^)]+)\)", markdown), start=1):
        alt = m.group(1).strip()
        raw = m.group(2).strip()
        if re.match(r"https?://", raw):
            abs_path = None
            exists = None
        else:
            abs_path = (draft_path.parent / raw).resolve()
            exists = abs_path.exists()
        images.append(
            {
                "index": idx,
                "alt": alt,
                "source": raw,
                "absolute_path": str(abs_path) if abs_path else raw,
                "exists": exists,
            }
        )
    return images


def remove_local_image_links(markdown: str, images: list[dict]) -> str:
    by_source = {img["source"]: img for img in images}

    def repl(match: re.Match) -> str:
        alt = match.group(1).strip() or "文章配图"
        raw = match.group(2).strip()
        img = by_source.get(raw)
        if img and not re.match(r"https?://", raw):
            return f"\n\n【配图 {img['index']}：{alt}，上传文件：{img['absolute_path']}】\n\n"
        return match.group(0)

    return re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", repl, markdown)


def make_summary(markdown: str, provided: str | None) -> str:
    if provided:
        return provided.strip()[:256]
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", markdown)
    text = re.sub(r"【配图\s*\d+：[^】]+】", "", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\|.*\|", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:220]


def parse_tags(value: str | None) -> list[str]:
    if not value:
        return DEFAULT_TAGS
    parts = re.split(r"[,，、\s]+", value.strip())
    return [p for p in parts if p][:8]


def make_context(text: str, start: int, end: int, window: int = 28) -> str:
    before = text[max(0, start - window) : start]
    match = text[start:end]
    after = text[end : end + window]
    return (before + match + after).replace("\n", " ")


def scan_policy_risks(text: str) -> list[dict]:
    findings: list[dict] = []
    for rule in POLICY_RISK_RULES:
        seen = set()
        for pattern in rule["patterns"]:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                token = match.group(0)
                key = (rule["id"], token)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    {
                        "id": rule["id"],
                        "severity": rule["severity"],
                        "label": rule["label"],
                        "match": token,
                        "context": make_context(text, match.start(), match.end()),
                        "suggestion": rule["suggestion"],
                    }
                )
    return findings


def markdown_to_html(markdown: str) -> str:
    lines = markdown.splitlines()
    out: list[str] = []
    in_ul = False
    in_ol = False
    in_table = False
    in_code = False
    code_lang = ""
    code_lines: list[str] = []

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    def close_table() -> None:
        nonlocal in_table
        if in_table:
            out.append("</tbody></table>")
            in_table = False

    def close_code() -> None:
        nonlocal in_code, code_lang, code_lines
        if in_code:
            cls = f' class="language-{html.escape(code_lang)}"' if code_lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(code_lines))}</code></pre>")
            in_code = False
            code_lang = ""
            code_lines = []

    for line in lines:
        raw = line.rstrip()
        code_open = re.match(r"^```([A-Za-z0-9_-]*)\s*$", raw)
        if code_open:
            if in_code:
                close_code()
            else:
                close_lists()
                close_table()
                in_code = True
                code_lang = code_open.group(1)
                code_lines = []
            continue
        if in_code:
            code_lines.append(raw)
            continue
        if not raw:
            close_lists()
            close_table()
            continue
        if re.match(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$", raw):
            continue
        if raw.strip().startswith("|") and raw.strip().endswith("|"):
            close_lists()
            cells = [c.strip() for c in raw.strip().strip("|").split("|")]
            if not in_table:
                out.append("<table><tbody>")
                in_table = True
            out.append("<tr>" + "".join(f"<td>{inline_html(c)}</td>" for c in cells) + "</tr>")
            continue
        close_table()
        m = re.match(r"^(#{1,6})\s+(.+)$", raw)
        if m:
            close_lists()
            level = min(len(m.group(1)), 6)
            out.append(f"<h{level}>{inline_html(m.group(2))}</h{level}>")
            continue
        m = re.match(r"^\s*[-*]\s+(.+)$", raw)
        if m:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{inline_html(m.group(1))}</li>")
            continue
        m = re.match(r"^\s*\d+\.\s+(.+)$", raw)
        if m:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{inline_html(m.group(1))}</li>")
            continue
        close_lists()
        out.append(f"<p>{inline_html(raw)}</p>")
    close_code()
    close_lists()
    close_table()
    return "\n".join(out) + "\n"


def inline_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', escaped)
    return escaped


def build_checks(title: str, body: str, summary: str, tags: list[str], images: list[dict]) -> tuple[list[str], list[str], list[dict]]:
    warnings: list[str] = []
    ok: list[str] = []
    if 5 <= len(title) <= 100:
        ok.append("标题长度符合 CSDN 5-100 字要求")
    else:
        warnings.append(f"标题长度为 {len(title)}，CSDN 通常要求 5-100 字")
    if len(body.strip()) >= 800:
        ok.append("正文长度足够")
    else:
        warnings.append("正文偏短，建议至少 800 字")
    if summary:
        ok.append("摘要已生成")
    else:
        warnings.append("摘要为空")
    if len(summary) > 256:
        warnings.append("摘要超过 256 字，建议缩短")
    if 2 <= len(tags) <= 8:
        ok.append("标签数量合理")
    else:
        warnings.append("标签数量建议 2-8 个")
    missing = [img for img in images if img["exists"] is False]
    if missing:
        warnings.append("存在找不到的本地图片：" + ", ".join(img["source"] for img in missing))
    elif images:
        ok.append("本地图片路径检查通过")
    risky = []
    review = []
    for claim in RISKY_CLAIMS:
        for match in re.finditer(re.escape(claim), body):
            ctx = body[max(0, match.start() - 24) : match.end() + 24]
            if any(marker in ctx for marker in ["不应该承诺", "不要承诺", "避免", "不写", "不能承诺", "不承诺"]):
                review.append(claim)
            else:
                risky.append(claim)
                break
    if risky:
        warnings.append("发现高风险绝对化表述：" + ", ".join(risky))
    else:
        ok.append("未发现内置高风险绝对化表述")
    if review:
        ok.append("风险词仅出现在否定/边界提示语境：" + ", ".join(sorted(set(review))))
    policy_findings = scan_policy_risks("\n".join([title, summary, body]))
    if policy_findings:
        block_count = sum(1 for item in policy_findings if item["severity"] == "block")
        review_count = sum(1 for item in policy_findings if item["severity"] != "block")
        warnings.append(f"CSDN 合规扫描命中 {len(policy_findings)} 项风险：block {block_count} 项，review {review_count} 项")
        for item in policy_findings[:12]:
            warnings.append(
                f"[{item['severity']}] {item['label']}：{item['match']}；建议：{item['suggestion']}"
            )
        if len(policy_findings) > 12:
            warnings.append(f"另有 {len(policy_findings) - 12} 项风险，详见 package.json 的 risk_findings")
    else:
        ok.append("CSDN 合规扫描未命中外链、二维码、账号交易或强购买导向")
    return ok, warnings, policy_findings


def write_outputs(args: argparse.Namespace) -> Path:
    draft_path = Path(args.draft).expanduser().resolve()
    markdown = read_text(draft_path)
    title = args.title.strip() if args.title else first_h1(markdown)
    if not title:
        raise SystemExit("No title found. Add an H1 or pass --title.")
    body = strip_internal_sections(markdown)
    images = resolve_images(body, draft_path)
    body_for_paste = remove_local_image_links(body, images)
    summary = make_summary(body_for_paste, args.summary)
    tags = parse_tags(args.tags)
    ok, warnings, risk_findings = build_checks(title, body_for_paste, summary, tags, images)

    base_out = Path(args.out_dir).expanduser().resolve() if args.out_dir else draft_path.parent / "prepared"
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = base_out / f"{stamp}-{slugify(title)}"
    out_dir.mkdir(parents=True, exist_ok=True)

    post_md = out_dir / "post.md"
    post_html = out_dir / "post.html"
    package_json = out_dir / "package.json"
    checklist = out_dir / "checklist.md"

    post_md.write_text(body_for_paste, encoding="utf-8")
    post_html.write_text(markdown_to_html(body_for_paste), encoding="utf-8")
    package = {
        "title": title,
        "summary": summary,
        "tags": tags,
        "source_draft": str(draft_path),
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "outputs": {
            "post_md": str(post_md),
            "post_html": str(post_html),
            "checklist": str(checklist),
        },
        "images": images,
        "checks_passed": ok,
        "warnings": warnings,
        "risk_findings": risk_findings,
    }
    package_json.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    checklist.write_text(make_checklist(package), encoding="utf-8")
    return out_dir


def make_checklist(package: dict) -> str:
    lines = [
        "# CSDN 发布检查清单",
        "",
        f"- 标题：{package['title']}",
        f"- 摘要：{package['summary']}",
        "- 标签：" + "、".join(package["tags"]),
        "",
        "## 检查通过",
        "",
    ]
    lines.extend(f"- {item}" for item in package["checks_passed"])
    lines.extend(["", "## 警告", ""])
    if package["warnings"]:
        lines.extend(f"- {item}" for item in package["warnings"])
    else:
        lines.append("- 无")
    lines.extend(["", "## 图片上传顺序", ""])
    if package["images"]:
        for img in package["images"]:
            lines.append(f"{img['index']}. {img['alt'] or '文章配图'}")
            lines.append(f"   - {img['absolute_path']}")
            lines.append(f"   - exists: {img['exists']}")
    else:
        lines.append("- 无本地图片")
    lines.extend(
        [
            "",
            "## 浏览器发布步骤",
            "",
            "1. 打开 CSDN 编辑器。",
            "2. 填标题。",
            "3. 将 `post.html` 和 `post.md` 作为剪贴板富文本/纯文本粘贴到正文。",
            "4. 按上方顺序上传图片，替换正文中的配图占位符。",
            "5. 设置标签、摘要、分类、可见性。",
            "6. 先保存草稿；最终公开发布前再次确认。",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", help="Markdown draft path")
    parser.add_argument("--out-dir", help="Directory for prepared packages")
    parser.add_argument("--title", help="Override title")
    parser.add_argument("--summary", help="Override summary")
    parser.add_argument("--tags", help="Comma/space separated CSDN tags")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    out_dir = write_outputs(parse_args(argv))
    print(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
