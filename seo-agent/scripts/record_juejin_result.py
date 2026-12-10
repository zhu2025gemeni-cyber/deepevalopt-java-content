#!/usr/bin/env python3
"""Record an observed Juejin draft or publication result without operating the browser."""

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
from urllib.parse import urlsplit


DRAFT_PATH_RE = re.compile(r"^/editor/drafts/\d+$")
POST_PATH_RE = re.compile(r"^/(?:spost|post)/\d+$")
STATUSES = {"draft_saved", "reviewing", "published", "rejected", "unknown"}


class ReceiptError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def validate_juejin_url(value: str, kind: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname != "juejin.cn":
        raise ReceiptError(f"{kind} must use https://juejin.cn")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ReceiptError(f"{kind} cannot contain credentials, query parameters, or fragments")
    pattern = DRAFT_PATH_RE if kind == "draft_url" else POST_PATH_RE
    if not pattern.fullmatch(parsed.path):
        raise ReceiptError(f"{kind} has an unexpected Juejin path")
    return value


def read_package(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ReceiptError(f"Package does not exist: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("platform") != "juejin" or value.get("mode") != "single_article":
        raise ReceiptError("Package is not a Juejin single-article package")
    if value.get("ready_for_draft") is not True:
        raise ReceiptError("Package was not ready for a Juejin draft")
    return value


def record(args: argparse.Namespace) -> dict[str, Any]:
    package_path = args.package.expanduser().resolve()
    package = read_package(package_path)
    if not args.draft_saved_verified:
        raise ReceiptError("--draft-saved-verified is required after observing 保存成功")
    draft_url = validate_juejin_url(args.draft_url, "draft_url")
    status = args.status
    if status not in STATUSES:
        raise ReceiptError(f"Unsupported status: {status}")

    post_url: str | None = None
    if args.post_url:
        post_url = validate_juejin_url(args.post_url, "post_url")
    if args.publication_submitted and not post_url:
        raise ReceiptError("--post-url is required with --publication-submitted")
    if post_url and not args.publication_submitted:
        raise ReceiptError("--publication-submitted is required when recording a public article URL")
    if status != "draft_saved" and not args.publication_submitted:
        raise ReceiptError("A non-draft status requires --publication-submitted")
    if status == "draft_saved" and args.publication_submitted:
        raise ReceiptError("draft_saved cannot be combined with --publication-submitted")

    screenshot: dict[str, Any] | None = None
    if args.screenshot:
        screenshot_path = args.screenshot.expanduser().resolve()
        if not screenshot_path.is_file():
            raise ReceiptError(f"Screenshot does not exist: {screenshot_path}")
        screenshot = {
            "path": str(screenshot_path),
            "sha256": sha256_file(screenshot_path),
        }

    receipt = {
        "schema_version": "1.0",
        "platform": "juejin",
        "mode": "single_article",
        "recorded_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "title": package["title"],
        "package": {
            "path": str(package_path),
            "sha256": sha256_file(package_path),
            "source_sha256": (package.get("source") or {}).get("sha256"),
            "body_template_sha256": package.get("body_template_sha256"),
        },
        "draft": {
            "url": draft_url,
            "saved_verified": True,
        },
        "publication": {
            "submitted": bool(args.publication_submitted),
            "url": post_url,
            "observed_status": status,
            "final_click_count": 1 if args.publication_submitted else 0,
        },
        "screenshot": screenshot,
        "notes": args.notes.strip() if args.notes else None,
    }
    output = args.output.expanduser().resolve()
    atomic_write_json(output, receipt)
    return {"receipt_path": str(output), **receipt}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--draft-url", required=True)
    parser.add_argument("--draft-saved-verified", action="store_true")
    parser.add_argument("--publication-submitted", action="store_true")
    parser.add_argument("--post-url")
    parser.add_argument("--status", choices=sorted(STATUSES), required=True)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--notes")
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str]) -> int:
    try:
        result = record(build_parser().parse_args(argv))
    except (ReceiptError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "receipt_path": result["receipt_path"],
                "status": result["publication"]["observed_status"],
                "post_url": result["publication"]["url"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
