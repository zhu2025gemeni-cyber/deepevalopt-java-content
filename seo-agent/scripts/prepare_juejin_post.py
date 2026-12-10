#!/usr/bin/env python3
"""Prepare a local Markdown article for one Juejin draft and publication flow."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
PLATFORM = "juejin"
CATEGORIES = {"后端", "前端", "Android", "iOS", "人工智能", "开发工具", "代码人生", "阅读"}
DROP_SECTIONS = {"发文信息", "备选标题", "发布后记录"}
PRIVATE_ROOT = Path(os.environ.get("CONTENT_PRIVATE_ROOT", str(Path.home() / ".private-content"))).expanduser().resolve()
MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
CSDN_IMAGE_PLACEHOLDER_RE = re.compile(r"【配图\s*\d+：(.+?)，上传文件：(.+?)】")
NEGATION_TERMS = ("不", "不是", "不建议", "不要", "不提供", "不能", "并非", "没有")

BLOCK_RULES = (
    (
        "absolute_or_bypass_claim",
        "绝对承诺或平台规避表达",
        re.compile(r"百分百(?:不封|防封|安全)|永久稳定|保证(?:不封|收录|安全)|官方内部渠道|绕过(?:风控|审核|限制)|规避平台规则", re.I),
        "删除绝对承诺和规避平台规则的表达，改成有边界的工程说明。",
    ),
    (
        "account_trade",
        "账号交易或批量供给",
        re.compile(r"(?:购买|出售|售卖|卖)(?:账号|成品号)|账号交易|账号池|号池|代开|批量交付", re.I),
        "删除账号交易、代开、号池和批量交付内容。",
    ),
    (
        "off_platform_contact",
        "站外联系方式或二维码导流",
        re.compile(r"二维码|扫码(?:联系|添加)|微信|QQ|Telegram|联系客服|联系我", re.I),
        "删除二维码和站外联系方式。",
    ),
)

REVIEW_RULES = (
    (
        "external_link",
        "外部链接",
        re.compile(r"https?://[^\s)）]+", re.I),
        "逐个确认链接必要性、目标地址和平台规则；首篇测试优先不放站外链接。",
    ),
    (
        "commercial_language",
        "商业或购买导向",
        re.compile(r"Conpera|购买|下单|支付|价格|低价|优惠|折扣|套餐|续费", re.I),
        "改成中性技术说明，并保留必要的关系披露。",
    ),
    (
        "sensitive_context",
        "需要人工复核的敏感语境",
        re.compile(r"中转|反代|代理|风控|防封|静态住宅\s*IP|号商", re.I),
        "确认内容是工程排障或风险教育，不是规避规则、交易或强转化文案。",
    ),
)


class PreparationError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def normalize_heading(line: str) -> tuple[int, str] | None:
    match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
    if not match:
        return None
    return len(match.group(1)), match.group(2).strip()


def strip_frontmatter(markdown: str) -> str:
    if not markdown.startswith("---\n"):
        return markdown
    end = markdown.find("\n---\n", 4)
    return markdown[end + 5 :] if end >= 0 else markdown


def first_h1(markdown: str) -> str | None:
    for line in strip_frontmatter(markdown).splitlines():
        heading = normalize_heading(line)
        if heading and heading[0] == 1:
            return heading[1]
    return None


def clean_markdown(markdown: str) -> str:
    text = strip_frontmatter(markdown)
    lines = text.splitlines()
    body_index = next(
        (
            index + 1
            for index, line in enumerate(lines)
            if (normalize_heading(line) or (0, ""))[1] == "正文"
        ),
        0,
    )
    lines = lines[body_index:]
    output: list[str] = []
    skipping = False
    removed_title = False
    in_fence = False

    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else normalize_heading(line)
        if heading and heading[1] in DROP_SECTIONS:
            skipping = True
            continue
        if heading and skipping:
            skipping = False
        if skipping:
            continue
        if heading and heading[1] == "正文":
            continue
        if heading and heading[0] == 1 and not removed_title:
            removed_title = True
            continue
        if heading and heading[0] == 1:
            line = "## " + heading[1]
        output.append(line.rstrip())

    cleaned = "\n".join(output).strip()
    cleaned = re.sub(r"<!--.*?-->", "", cleaned, flags=re.S)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned + "\n" if cleaned else ""


def resolve_local_path(raw: str, base_dir: Path) -> Path:
    value = raw.strip().strip("<>")
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base_dir / path).resolve()


def path_is_private(path: Path) -> bool:
    try:
        path.relative_to(PRIVATE_ROOT)
        return True
    except ValueError:
        return False


def is_supported_image(path: Path) -> bool:
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return False
    return (
        head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith(b"\xff\xd8\xff")
        or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
    )


def image_record(index: int, alt: str, source: str, path: Path | None) -> dict[str, Any]:
    marker = f"{{{{JUEJIN_IMAGE_{index:02d}}}}}"
    if path is None:
        return {
            "index": index,
            "marker": marker,
            "alt": alt or "文章配图",
            "kind": "remote",
            "source": source,
            "absolute_path": None,
            "exists": None,
            "sha256": None,
        }
    exists = path.is_file()
    return {
        "index": index,
        "marker": marker,
        "alt": alt or "文章配图",
        "kind": "local",
        "source": source,
        "absolute_path": str(path),
        "exists": exists,
        "sha256": sha256_file(path) if exists else None,
    }


def replace_images(markdown: str, draft_path: Path) -> tuple[str, list[dict[str, Any]]]:
    images: list[dict[str, Any]] = []

    def markdown_replacement(match: re.Match[str]) -> str:
        alt = match.group(1).strip()
        raw = match.group(2).strip()
        index = len(images) + 1
        if re.match(r"https?://", raw, flags=re.I):
            record = image_record(index, alt, raw, None)
            images.append(record)
            return match.group(0)
        path = resolve_local_path(raw, draft_path.parent)
        record = image_record(index, alt, raw, path)
        images.append(record)
        return record["marker"]

    rendered = MARKDOWN_IMAGE_RE.sub(markdown_replacement, markdown)

    def placeholder_replacement(match: re.Match[str]) -> str:
        alt = match.group(1).strip()
        raw = match.group(2).strip()
        index = len(images) + 1
        path = resolve_local_path(raw, draft_path.parent)
        record = image_record(index, alt, raw, path)
        images.append(record)
        return record["marker"]

    rendered = CSDN_IMAGE_PLACEHOLDER_RE.sub(placeholder_replacement, rendered)
    return rendered, images


def plain_text(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    text = re.sub(r"\{\{JUEJIN_IMAGE_\d+\}\}", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.M)
    text = re.sub(r"\|.*\|", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def make_summary(markdown: str, supplied: str | None) -> str:
    summary = (supplied or plain_text(markdown)).strip()
    return summary[:100]


def parse_tags(values: list[str] | None) -> list[str]:
    source = values or ["人工智能"]
    tags: list[str] = []
    for value in source:
        for tag in re.split(r"[,，、]", value):
            normalized = tag.strip()
            if normalized and normalized not in tags:
                tags.append(normalized)
    return tags[:3]


def is_negated(text: str, start: int) -> bool:
    prefix = text[max(0, start - 16) : start]
    return any(term in prefix for term in NEGATION_TERMS)


def scan_rules(text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for severity, rules in (("block", BLOCK_RULES), ("review", REVIEW_RULES)):
        for rule_id, label, pattern, suggestion in rules:
            seen: set[str] = set()
            for match in pattern.finditer(text):
                token = match.group(0)
                if token in seen or (severity == "block" and is_negated(text, match.start())):
                    continue
                seen.add(token)
                findings.append(
                    {
                        "id": rule_id,
                        "severity": severity,
                        "label": label,
                        "match": token,
                        "suggestion": suggestion,
                    }
                )
    return findings


def prepare(args: argparse.Namespace) -> dict[str, Any]:
    draft_path = args.draft.expanduser().resolve()
    if not draft_path.is_file():
        raise PreparationError(f"Draft does not exist: {draft_path}")
    if path_is_private(draft_path):
        raise PreparationError("Draft cannot come from the private credential workspace")
    raw = draft_path.read_text(encoding="utf-8")
    title = (args.title or first_h1(raw) or "").strip()
    body = clean_markdown(raw)
    body_template, images = replace_images(body, draft_path)
    if args.disclosure:
        body_template = f"> {args.disclosure.strip()}\n\n{body_template.lstrip()}"
    summary = make_summary(body_template, args.summary)
    tags = parse_tags(args.tag)
    category = args.category.strip()
    blockers: list[str] = []
    checks: list[str] = []

    if not 5 <= len(title) <= 100:
        blockers.append("Title must contain 5..100 characters")
    else:
        checks.append("Title length is 5..100 characters")
    if len(plain_text(body_template)) < 300:
        blockers.append("Public body must contain at least 300 readable characters")
    else:
        checks.append("Public body contains at least 300 readable characters")
    if not summary:
        blockers.append("Summary is required")
    else:
        checks.append("Summary is present and at most 100 characters")
    if category not in CATEGORIES:
        blockers.append(f"Unsupported Juejin category: {category}")
    else:
        checks.append("Category is a current observed Juejin category")
    if not tags:
        blockers.append("At least one Juejin tag is required")
    else:
        checks.append("One to three requested tags are present")

    for image in images:
        if image["kind"] == "local":
            path = Path(image["absolute_path"])
            if path_is_private(path):
                blockers.append(f"Image {image['index']} is inside the private credential workspace")
            elif not image["exists"]:
                blockers.append(f"Image {image['index']} is missing: {path}")
            elif not is_supported_image(path):
                blockers.append(f"Image {image['index']} is not a valid PNG, JPEG, or WebP file")
    if images and not any(item.startswith("Image ") for item in blockers):
        checks.append("All local article images exist and have supported image signatures")

    cover_path: Path | None = None
    if args.cover:
        cover_path = resolve_local_path(str(args.cover), draft_path.parent)
    else:
        first_local = next((item for item in images if item["kind"] == "local" and item["exists"]), None)
        if first_local:
            cover_path = Path(first_local["absolute_path"])
    cover: dict[str, Any] | None = None
    if cover_path:
        cover = {
            "absolute_path": str(cover_path),
            "exists": cover_path.is_file(),
            "sha256": sha256_file(cover_path) if cover_path.is_file() else None,
        }
        if path_is_private(cover_path) or not cover_path.is_file() or not is_supported_image(cover_path):
            blockers.append("Cover must be a valid non-private PNG, JPEG, or WebP file")
        else:
            checks.append("Cover image exists and has a supported image signature")

    findings = scan_rules("\n".join((title, summary, body_template)))
    blockers.extend(
        f"[{item['label']}] {item['match']}: {item['suggestion']}"
        for item in findings
        if item["severity"] == "block"
    )
    warnings = [
        f"[{item['label']}] {item['match']}: {item['suggestion']}"
        for item in findings
        if item["severity"] == "review"
    ]
    warnings.extend(
        f"Remote image {item['index']} must be reviewed in the Juejin preview"
        for item in images
        if item["kind"] == "remote"
    )
    if not cover:
        warnings.append("No cover image selected; add one in the Juejin publish panel when appropriate")

    out_dir = args.out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    body_path = out_dir / "post.template.md"
    atomic_write_text(body_path, body_template)
    package = {
        "schema_version": SCHEMA_VERSION,
        "platform": PLATFORM,
        "mode": "single_article",
        "created_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "source": {
            "path": str(draft_path),
            "sha256": sha256_file(draft_path),
        },
        "title": title,
        "summary": summary,
        "category": category,
        "tags": tags,
        "body_template_path": str(body_path),
        "body_template_sha256": sha256_file(body_path),
        "images": images,
        "cover": cover,
        "checks_passed": checks,
        "risk_findings": findings,
        "warnings": warnings,
        "blockers": blockers,
        "ready_for_draft": not blockers,
        "draft_required": True,
        "public_publish_authorized": False,
    }
    package_path = out_dir / "package.json"
    atomic_write_json(package_path, package)
    checklist = [
        "# Juejin Single-Article Checklist",
        "",
        f"- Package ready for draft: `{'yes' if package['ready_for_draft'] else 'no'}`",
        "- Process exactly one Juejin article.",
        "- Upload local images and replace every `{{JUEJIN_IMAGE_NN}}` marker with the returned Juejin Markdown.",
        "- Verify the exact title, body, images, disclosure, category, tag, cover, and summary.",
        "- Wait for `保存成功` and record the `/editor/drafts/<id>` URL before any public action.",
        "- Require explicit current user approval before clicking `确定并发布`.",
        "- Click the final publish button at most once; never retry an unknown result.",
        "- Record the `/spost/<id>` or `/post/<id>` URL and observed platform status.",
    ]
    atomic_write_text(out_dir / "checklist.md", "\n".join(checklist) + "\n")
    return {"package_path": str(package_path), **package}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--title")
    parser.add_argument("--summary")
    parser.add_argument("--category", default="人工智能")
    parser.add_argument("--tag", action="append", help="Repeat for multiple requested tags")
    parser.add_argument("--cover", type=Path)
    parser.add_argument("--disclosure")
    return parser


def main(argv: list[str]) -> int:
    try:
        result = prepare(build_parser().parse_args(argv))
    except (PreparationError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "package_path": result["package_path"],
                "ready_for_draft": result["ready_for_draft"],
                "image_count": len(result["images"]),
                "warning_count": len(result["warnings"]),
                "blocker_count": len(result["blockers"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["ready_for_draft"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
