#!/usr/bin/env python3
"""Scan Markdown drafts for CSDN publishing risks."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def load_prepare_module():
    module_path = Path(__file__).with_name("prepare_csdn_post.py")
    spec = importlib.util.spec_from_file_location("prepare_csdn_post", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def public_text(path: Path, module) -> str:
    text = path.read_text(encoding="utf-8")
    if "\n## 正文" in text or text.startswith("## 正文"):
        title = module.first_h1(text) or ""
        return "\n".join([title, module.strip_internal_sections(text)])
    return text


def scan_file(path: Path, module) -> dict:
    text = public_text(path, module)
    scanner = module.scan_policy_risks
    findings = scanner(text)
    return {
        "path": str(path),
        "finding_count": len(findings),
        "block_count": sum(1 for item in findings if item["severity"] == "block"),
        "review_count": sum(1 for item in findings if item["severity"] != "block"),
        "findings": findings,
    }


def print_markdown(results: list[dict]) -> None:
    for result in results:
        print(f"# {result['path']}")
        print()
        print(f"- findings: {result['finding_count']}")
        print(f"- block: {result['block_count']}")
        print(f"- review: {result['review_count']}")
        print()
        if not result["findings"]:
            print("未命中当前内置风险规则。")
            print()
            continue
        print("| severity | label | match | suggestion |")
        print("| --- | --- | --- | --- |")
        for item in result["findings"]:
            print(
                "| {severity} | {label} | {match} | {suggestion} |".format(
                    severity=item["severity"],
                    label=item["label"],
                    match=item["match"].replace("|", "\\|"),
                    suggestion=item["suggestion"].replace("|", "\\|"),
                )
            )
        print()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="Markdown files to scan")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of Markdown")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    module = load_prepare_module()
    results = [scan_file(Path(path).expanduser().resolve(), module) for path in args.paths]
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print_markdown(results)
    return 1 if any(result["block_count"] for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
