#!/usr/bin/env python3
"""Create and audit draft-only multi-platform campaign queues."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlsplit


SCHEMA_VERSION = "1.0"
CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
CONTRACT_FIELDS = (
    "reader",
    "target_question",
    "article_promise",
    "conpera_role",
    "evidence_available",
    "primary_promotion_goal",
    "primary_internal_cta",
    "optional_secondary_cta",
    "relationship_disclosure",
    "target_platforms",
    "excluded_claims",
)
ADAPTERS = {
    "csdn": "csdn-publish-zhw",
    "zhihu": "marketing-zhihu-publish-zhw",
    "juejin": "marketing-juejin-publish-zhw",
    "segmentfault": "marketing-segmentfault-publish-zhw",
    "v2ex": "marketing-v2ex-publish-zhw",
    "sspai": "marketing-sspai-publish-zhw",
    "toutiao": "marketing-toutiao-publish-zhw",
}
TRUSTED_ADAPTER_STATUS = {
    "csdn": "active",
    "zhihu": "scaffold",
    "juejin": "scaffold",
    "segmentfault": "scaffold",
    "v2ex": "scaffold",
    "sspai": "scaffold",
    "toutiao": "scaffold",
}
ROUTE_STATES = {
    "waiting_previous",
    "checks_passed",
    "draft_queued",
    "draft_saved",
    "draft_verified",
    "retry_wait",
    "blocked",
    "reconcile_required",
    "cancelled",
    "failed",
}
SECRET_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "cookies",
    "password",
    "secret",
    "session",
    "session_id",
    "token",
}
URL_SECRET_KEYS = SECRET_KEYS | {
    "sig",
    "signature",
    "x-amz-credential",
    "x-amz-signature",
    "x-goog-credential",
    "x-goog-signature",
}
FAILURE_STAGES = {"prepare", "editor_fill", "save_draft"}
PRIVATE_ROOT = Path(os.environ.get("CONTENT_PRIVATE_ROOT", str(Path.home() / ".private-content"))).expanduser().resolve()
MATERIAL_ID_RE = re.compile(r"^mat-[a-z0-9]+$")
REVISION_ID_RE = re.compile(r"^rev-[a-z0-9]+$")
CLAIM_ID_RE = re.compile(r"^clm-[a-z0-9]+$")
ASSET_ID_RE = re.compile(r"^ast-[a-z0-9]+$")


class CampaignError(ValueError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_time(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise CampaignError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise CampaignError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def validate_campaign_id(campaign_id: str) -> str:
    value = require_string(campaign_id, "campaign_id")
    if not CAMPAIGN_ID_RE.fullmatch(value):
        raise CampaignError("campaign_id must use lowercase letters, digits, and single hyphens")
    return value


def validate_id(value: Any, pattern: re.Pattern[str], field: str) -> str:
    text = require_string(value, field)
    if not pattern.fullmatch(text):
        raise CampaignError(f"{field} has an invalid identifier")
    return text


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CampaignError(f"Cannot read JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise CampaignError(f"Expected a JSON object in {path}")
    return value


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def atomic_write_jsonl(path: Path, values: Iterable[dict[str, Any]]) -> None:
    lines = [json.dumps(item, ensure_ascii=False, sort_keys=True) for item in values]
    atomic_write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CampaignError(f"{field} must be a non-empty string")
    return value.strip()


def assert_no_secret_keys(value: Any, location: str = "input") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in SECRET_KEYS:
                raise CampaignError(f"Secret-like field is not allowed at {location}.{key}")
            assert_no_secret_keys(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            assert_no_secret_keys(item, f"{location}[{index}]")


def resolve_path(value: str, base_dir: Path) -> Path:
    path = Path(require_string(value, "path")).expanduser()
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    else:
        path = path.resolve()
    try:
        path.relative_to(PRIVATE_ROOT)
    except ValueError:
        pass
    else:
        raise CampaignError(f"Private handoff files cannot enter a campaign: {path}")
    if not path.is_file():
        raise CampaignError(f"File does not exist: {path}")
    return path


def campaign_path(workspace: Path, campaign_id: str) -> Path:
    safe_id = validate_campaign_id(campaign_id)
    root = workspace.expanduser().resolve()
    campaigns_root = (root / "campaigns").resolve()
    try:
        campaigns_root.relative_to(root)
    except ValueError as exc:
        raise CampaignError("Campaigns directory escapes the distribution workspace") from exc
    candidate = (campaigns_root / safe_id).resolve()
    try:
        candidate.relative_to(campaigns_root)
    except ValueError as exc:
        raise CampaignError("Campaign path escapes the distribution workspace") from exc
    return candidate


def manifest_path(workspace: Path, campaign_id: str) -> Path:
    return campaign_path(workspace, campaign_id) / "campaign.json"


@contextmanager
def file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def locked_campaign(workspace: Path, campaign_id: str):
    directory = campaign_path(workspace, campaign_id)
    with file_lock(directory / ".campaign.lock"):
        manifest_file = directory / "campaign.json"
        if not manifest_file.is_file():
            raise CampaignError(f"Campaign not found: {campaign_id}")
        yield directory, read_json(manifest_file)


def ensure_nonprivate_path(path: Path, field: str) -> Path:
    resolved = path.expanduser().resolve()
    try:
        resolved.relative_to(PRIVATE_ROOT)
    except ValueError:
        return resolved
    raise CampaignError(f"{field} cannot use private handoff data")


def is_image_file(path: Path) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if path.suffix.lower() == ".png":
        if len(data) < 57 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return False
        position = 8
        seen_ihdr = False
        seen_iend = False
        try:
            while position + 12 <= len(data):
                length = struct.unpack(">I", data[position : position + 4])[0]
                chunk_type = data[position + 4 : position + 8]
                chunk_end = position + 12 + length
                if chunk_end > len(data):
                    return False
                chunk_data = data[position + 8 : position + 8 + length]
                expected_crc = struct.unpack(">I", data[position + 8 + length : chunk_end])[0]
                if zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF != expected_crc:
                    return False
                if chunk_type == b"IHDR":
                    if seen_ihdr or length != 13 or position != 8:
                        return False
                    width, height = struct.unpack(">II", chunk_data[:8])
                    if width == 0 or height == 0:
                        return False
                    seen_ihdr = True
                elif chunk_type == b"IEND":
                    if length != 0:
                        return False
                    seen_iend = True
                    return seen_ihdr and chunk_end == len(data)
                position = chunk_end
        except (struct.error, zlib.error):
            return False
        return seen_ihdr and seen_iend
    if path.suffix.lower() in {".jpg", ".jpeg"}:
        return len(data) >= 4 and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")
    if path.suffix.lower() == ".webp":
        if len(data) < 12 or not data.startswith(b"RIFF") or data[8:12] != b"WEBP":
            return False
        declared_size = int.from_bytes(data[4:8], "little") + 8
        return declared_size <= len(data)
    return False


def validate_editor_url(value: str | None) -> None:
    if value is None:
        return
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise CampaignError("editor_url must be an absolute HTTP(S) URL")
    for key, _item in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in URL_SECRET_KEYS or lowered.endswith("_token") or lowered.endswith("_signature"):
            raise CampaignError("editor_url must not contain credential-like query parameters")


def safe_campaign_file(directory: Path, relative: str, field: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise CampaignError(f"{field} must be a non-empty campaign-relative path")
    root = directory.resolve()
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise CampaignError(f"{field} escapes the campaign directory") from exc
    return candidate


def visible_body(text: str) -> str:
    without_comments = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    without_fences = re.sub(r"(?:```|~~~).*?(?:```|~~~)", "", without_comments, flags=re.DOTALL)
    return re.sub(r"`[^`]*`", "", without_fences)


def normalized_risk_text(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", visible_body(text).lower())


def cta_uses_external_link(body: str, cta_text: str) -> bool:
    for label, url in re.findall(r"\[([^\]]+)\]\((https?://[^)]+)\)", body, flags=re.IGNORECASE):
        if cta_text in label or label in cta_text:
            return True
    for url, label in re.findall(
        r"<a\s+[^>]*href=[\"'](https?://[^\"']+)[\"'][^>]*>(.*?)</a>",
        body,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        if cta_text in re.sub(r"<[^>]+>", "", label):
            return True
    return False


def route_contract_payload(route: dict[str, Any]) -> dict[str, Any]:
    return {
        "platform": route.get("platform"),
        "title": route.get("title"),
        "adapter_skill": route.get("adapter_skill"),
        "adapter_status": route.get("adapter_status"),
        "account_alias": route.get("account_alias"),
        "order": route.get("order"),
        "body_sha256": route.get("body_sha256"),
        "normalized_body_sha256": route.get("normalized_body_sha256"),
        "primary_cta": route.get("primary_cta"),
        "relationship_disclosure": route.get("relationship_disclosure"),
        "adaptation_notes": route.get("adaptation_notes"),
        "quality_gate": route.get("quality_gate"),
        "risk_findings": route.get("risk_findings"),
        "not_before": route.get("not_before"),
    }


def route_contract_sha256(route: dict[str, Any]) -> str:
    return sha256_json(route_contract_payload(route))


def append_event(directory: Path, event: dict[str, Any]) -> None:
    path = directory / "events.jsonl"
    events = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    events.append({"at": now_iso(), **event})
    atomic_write_jsonl(path, events)


def normalize_body(text: str) -> str:
    return re.sub(r"\s+", "", visible_body(text)).lower()


def ngrams(text: str, size: int = 5) -> set[str]:
    normalized = normalize_body(text)
    if len(normalized) <= size:
        return {normalized} if normalized else set()
    return {normalized[index : index + size] for index in range(len(normalized) - size + 1)}


def similarity(left: str, right: str) -> float:
    left_set = ngrams(left)
    right_set = ngrams(right)
    if not left_set and not right_set:
        return 1.0
    union = left_set | right_set
    return len(left_set & right_set) / len(union) if union else 0.0


def validate_contract(contract: dict[str, Any]) -> None:
    missing = [field for field in CONTRACT_FIELDS if field not in contract]
    if missing:
        raise CampaignError(f"Campaign contract missing fields: {missing}")
    for field in ("reader", "target_question", "article_promise", "conpera_role", "primary_promotion_goal"):
        require_string(contract.get(field), f"contract.{field}")
    evidence = contract.get("evidence_available")
    targets = contract.get("target_platforms")
    excluded = contract.get("excluded_claims")
    if not isinstance(evidence, list) or not evidence or not all(isinstance(item, str) and item for item in evidence):
        raise CampaignError("contract.evidence_available must be a non-empty material ID list")
    if not isinstance(targets, list) or not targets or not all(item in ADAPTERS for item in targets):
        raise CampaignError(f"contract.target_platforms must use supported platforms: {sorted(ADAPTERS)}")
    if not isinstance(excluded, list) or not all(isinstance(item, str) and item.strip() for item in excluded):
        raise CampaignError("contract.excluded_claims must be a string array")
    primary = contract.get("primary_internal_cta")
    if not isinstance(primary, dict):
        raise CampaignError("contract.primary_internal_cta must be an object")
    require_string(primary.get("intent"), "contract.primary_internal_cta.intent")
    require_string(primary.get("destination_kind"), "contract.primary_internal_cta.destination_kind")
    secondary = contract.get("optional_secondary_cta")
    if secondary is not None and not isinstance(secondary, dict):
        raise CampaignError("contract.optional_secondary_cta must be null or an object")
    disclosure = contract.get("relationship_disclosure")
    if not isinstance(disclosure, dict) or not isinstance(disclosure.get("required"), bool):
        raise CampaignError("contract.relationship_disclosure requires a boolean required field")
    if disclosure["required"]:
        require_string(disclosure.get("text"), "contract.relationship_disclosure.text")


def validate_material_refs(material_library: Path, references: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    if not references:
        return ["At least one curated material reference is required"]
    for index, ref in enumerate(references):
        if not isinstance(ref, dict):
            errors.append(f"materials[{index}] must be an object")
            continue
        try:
            material_id = validate_id(ref.get("material_id"), MATERIAL_ID_RE, f"materials[{index}].material_id")
            revision_id = validate_id(ref.get("revision_id"), REVISION_ID_RE, f"materials[{index}].revision_id")
        except CampaignError as exc:
            errors.append(str(exc))
            continue
        record_file = material_library / "records" / f"{material_id}.json"
        if not record_file.is_file():
            errors.append(f"Material record not found: {material_id}")
            continue
        record = read_json(record_file)
        if record.get("status") not in {"selected", "used"}:
            errors.append(f"Material {material_id} must be selected or used, found {record.get('status')}")
        revision = next((item for item in record.get("revisions", []) if item.get("revision_id") == revision_id), None)
        if not revision:
            errors.append(f"Revision {revision_id} not found in {material_id}")
            continue
        claim_ids = ref.get("claim_ids")
        if not isinstance(claim_ids, list) or not claim_ids:
            errors.append(f"materials[{index}].claim_ids must be a non-empty list")
            claim_ids = []
        claims = {item.get("claim_id"): item for item in revision.get("claims", [])}
        for claim_id in claim_ids:
            if not isinstance(claim_id, str) or not CLAIM_ID_RE.fullmatch(claim_id):
                errors.append(f"Invalid claim ID: {claim_id}")
                continue
            claim = claims.get(claim_id)
            if not claim:
                errors.append(f"Claim {claim_id} not found in {material_id}/{revision_id}")
            elif claim.get("publishable") is not True or claim.get("category") == "unverified":
                errors.append(f"Claim {claim_id} is not publishable")
        assets = {item.get("asset_id"): item for item in revision.get("assets", [])}
        asset_ids = ref.get("asset_ids", [])
        if not isinstance(asset_ids, list):
            errors.append(f"materials[{index}].asset_ids must be a list")
            asset_ids = []
        for asset_id in asset_ids:
            if not isinstance(asset_id, str) or not ASSET_ID_RE.fullmatch(asset_id):
                errors.append(f"Invalid asset ID: {asset_id}")
                continue
            asset = assets.get(asset_id)
            if not asset:
                errors.append(f"Asset {asset_id} not found in {material_id}/{revision_id}")
            elif asset.get("usage_allowed") is not True:
                errors.append(f"Asset {asset_id} has no reuse permission")
    return errors


def validate_target(target: dict[str, Any], body: str, index: int, contract: dict[str, Any]) -> dict[str, Any]:
    platform = target.get("platform")
    if platform not in ADAPTERS:
        raise CampaignError(f"targets[{index}].platform must be one of {sorted(ADAPTERS)}")
    title = require_string(target.get("title"), f"targets[{index}].title")
    cta = target.get("primary_cta")
    if not isinstance(cta, dict):
        raise CampaignError(f"targets[{index}].primary_cta must be an object")
    cta_text = require_string(cta.get("text"), f"targets[{index}].primary_cta.text")
    destination = require_string(cta.get("destination"), f"targets[{index}].primary_cta.destination")
    if re.match(r"https?://", destination, re.IGNORECASE):
        raise CampaignError(f"targets[{index}] CTA destination must stay inside the target platform")
    public_body = visible_body(body)
    if cta_text not in public_body:
        raise CampaignError(f"targets[{index}] CTA text is missing from the exact variant body")
    if cta_uses_external_link(body, cta_text):
        raise CampaignError(f"targets[{index}] primary CTA cannot be an external Markdown/HTML link")
    disclosure = require_string(target.get("relationship_disclosure"), f"targets[{index}].relationship_disclosure")
    if disclosure not in public_body:
        raise CampaignError(f"targets[{index}] disclosure is missing from the exact variant body")
    required_disclosure = (contract.get("relationship_disclosure") or {}).get("text")
    if (contract.get("relationship_disclosure") or {}).get("required") and disclosure != required_disclosure:
        raise CampaignError(f"targets[{index}] disclosure must preserve the campaign disclosure exactly")
    lowered_body = normalized_risk_text(body)
    for excluded_claim in contract.get("excluded_claims", []):
        if normalized_risk_text(excluded_claim) in lowered_body:
            raise CampaignError(f"targets[{index}] contains excluded claim text: {excluded_claim}")
    adaptation_notes = require_string(target.get("adaptation_notes"), f"targets[{index}].adaptation_notes")
    quality = target.get("quality_gate")
    if not isinstance(quality, dict):
        raise CampaignError(f"targets[{index}].quality_gate must be an object")
    score = quality.get("score")
    blockers = quality.get("blocking_failures")
    if not isinstance(score, int) or score < 9 or score > 12:
        raise CampaignError(f"targets[{index}] quality score must be 9..12")
    if not isinstance(blockers, list) or blockers:
        raise CampaignError(f"targets[{index}] must have no blocking failures")
    adapter_skill = target.get("adapter_skill") or ADAPTERS[platform]
    if platform == "csdn" and adapter_skill != "csdn-publish-zhw":
        raise CampaignError("CSDN must use active csdn-publish-zhw until successor parity is proven")
    if platform != "csdn" and adapter_skill != ADAPTERS[platform]:
        raise CampaignError(f"{platform} must use adapter {ADAPTERS[platform]}")
    account_alias = target.get("account_alias")
    if account_alias is not None:
        require_string(account_alias, f"targets[{index}].account_alias")
    trusted_status = TRUSTED_ADAPTER_STATUS[platform]
    supplied_status = target.get("adapter_status")
    if supplied_status is not None and supplied_status != trusted_status:
        raise CampaignError(f"targets[{index}].adapter_status is trusted registry data and must be {trusted_status}")
    not_before = target.get("not_before")
    if not_before is not None:
        parse_time(not_before, f"targets[{index}].not_before")
    retry_policy = target.get("retry_policy") or {"max_attempts": 2, "backoff_seconds": [60, 300]}
    if not isinstance(retry_policy, dict) or not isinstance(retry_policy.get("max_attempts"), int):
        raise CampaignError(f"targets[{index}].retry_policy is invalid")
    if retry_policy["max_attempts"] < 1 or retry_policy["max_attempts"] > 5:
        raise CampaignError(f"targets[{index}].retry_policy.max_attempts must be 1..5")
    backoff = retry_policy.get("backoff_seconds")
    if (
        not isinstance(backoff, list)
        or len(backoff) < retry_policy["max_attempts"]
        or not all(isinstance(item, int) and item >= 1 for item in backoff)
    ):
        raise CampaignError(f"targets[{index}].retry_policy.backoff_seconds must cover every attempt with positive seconds")
    order = target.get("order", index + 1)
    if not isinstance(order, int) or isinstance(order, bool) or order < 1:
        raise CampaignError(f"targets[{index}].order must be a positive integer")
    return {
        "platform": platform,
        "title": title,
        "adapter_skill": adapter_skill,
        "adapter_status": trusted_status,
        "account_alias": account_alias,
        "order": order,
        "not_before": not_before,
        "primary_cta": {"text": cta_text, "destination": destination},
        "relationship_disclosure": disclosure,
        "adaptation_notes": adaptation_notes,
        "quality_gate": quality,
        "risk_findings": target.get("risk_findings", []),
        "retry_policy": retry_policy,
    }


def derive_campaign_state(manifest: dict[str, Any]) -> str:
    routes = manifest.get("routes", [])
    states = [route.get("state") for route in routes]
    if any(state == "reconcile_required" for state in states):
        return "reconcile_required"
    if any(state in {"blocked", "failed"} for state in states):
        return "blocked"
    if states and all(state in {"draft_verified", "cancelled"} for state in states):
        return "drafts_complete"
    active_platform = (manifest.get("execution_policy") or {}).get("active_platform")
    active = next((route for route in routes if route.get("platform") == active_platform), None)
    if active and active.get("state") == "draft_verified":
        return "cooldown"
    if active and active.get("state") == "draft_saved":
        return "draft_saved"
    if active and active.get("state") in {"draft_queued", "retry_wait"}:
        return "draft_queued"
    return "ready_for_draft_approval"


def get_active_route(manifest: dict[str, Any]) -> dict[str, Any]:
    active_platform = (manifest.get("execution_policy") or {}).get("active_platform")
    if not active_platform:
        raise CampaignError("Serial campaign has no active platform")
    return get_route(manifest, active_platform)


def definition_payload(
    campaign_id: str,
    intake: dict[str, Any],
    master_hash: str,
    target_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "campaign_id": campaign_id,
        "name": intake.get("name"),
        "brand": intake.get("brand"),
        "material_library": str(Path(intake["material_library"]).expanduser().resolve()),
        "materials": intake.get("materials"),
        "contract": intake.get("contract"),
        "master_sha256": master_hash,
        "targets": target_specs,
        "execution_policy": {
            "mode": "serial",
            "cooldown_seconds": intake.get("cooldown_seconds", 300),
        },
    }


def cross_campaign_duplicates(
    workspace: Path, campaign_id: str, routes: list[dict[str, Any]]
) -> list[str]:
    duplicates: list[str] = []
    campaigns_root = workspace.expanduser().resolve() / "campaigns"
    if not campaigns_root.exists():
        return duplicates
    candidate_hashes = {
        route.get("normalized_body_sha256") or route["body_sha256"] for route in routes
    }
    for other_path in sorted(campaigns_root.glob("*/campaign.json")):
        other_id = other_path.parent.name
        if other_id == campaign_id or not CAMPAIGN_ID_RE.fullmatch(other_id):
            continue
        try:
            other = read_json(other_path)
        except CampaignError:
            continue
        for route in other.get("routes", []):
            normalized_hash = route.get("normalized_body_sha256") or route.get("body_sha256")
            if normalized_hash in candidate_hashes and route.get("state") != "cancelled":
                duplicates.append(
                    f"Duplicate body already queued for {route.get('platform')} in campaign {other_id}"
                )
    return duplicates


def create_campaign(workspace: Path, input_path: Path) -> dict[str, Any]:
    intake = read_json(input_path)
    assert_no_secret_keys(intake)
    base_dir = input_path.parent.resolve()
    campaign_id = validate_campaign_id(intake.get("campaign_id"))
    require_string(intake.get("name"), "name")
    require_string(intake.get("brand"), "brand")
    contract = intake.get("contract")
    if not isinstance(contract, dict):
        raise CampaignError("contract must be an object")
    validate_contract(contract)
    materials = intake.get("materials")
    if not isinstance(materials, list):
        raise CampaignError("materials must be an array")
    material_library = ensure_nonprivate_path(
        Path(require_string(intake.get("material_library"), "material_library")),
        "material_library",
    )
    material_errors = validate_material_refs(material_library, materials)
    if material_errors:
        raise CampaignError("; ".join(material_errors))
    referenced_ids = [item.get("material_id") for item in materials]
    if sorted(set(contract["evidence_available"])) != sorted(set(referenced_ids)):
        raise CampaignError("contract.evidence_available must match materials[].material_id")
    master_path = resolve_path(intake.get("master_draft_path"), base_dir)
    master_hash = sha256_file(master_path)
    master_body = master_path.read_text(encoding="utf-8")
    required_disclosure = (contract.get("relationship_disclosure") or {}).get("text")
    if (contract.get("relationship_disclosure") or {}).get("required") and required_disclosure not in visible_body(master_body):
        raise CampaignError("Master draft must contain the required relationship disclosure")
    normalized_master = normalized_risk_text(master_body)
    for excluded_claim in contract.get("excluded_claims", []):
        if normalized_risk_text(excluded_claim) in normalized_master:
            raise CampaignError(f"Master draft contains excluded claim text: {excluded_claim}")
    targets = intake.get("targets")
    if not isinstance(targets, list) or len(targets) < 2:
        raise CampaignError("At least two platform targets are required for a distribution campaign")
    platforms = [target.get("platform") for target in targets if isinstance(target, dict)]
    if len(platforms) != len(set(platforms)):
        raise CampaignError("Each target platform may appear only once")
    if sorted(platforms) != sorted(contract["target_platforms"]):
        raise CampaignError("contract.target_platforms must match targets[].platform")

    target_specs = []
    variant_sources: list[tuple[Path, str]] = []
    cta_texts: set[str] = set()
    for index, target in enumerate(targets):
        if not isinstance(target, dict):
            raise CampaignError(f"targets[{index}] must be an object")
        variant_path = resolve_path(target.get("variant_path"), base_dir)
        body = variant_path.read_text(encoding="utf-8")
        normalized = validate_target(target, body, index, contract)
        if normalized["primary_cta"]["text"] in cta_texts:
            raise CampaignError("Platform-native CTA text must differ across variants")
        cta_texts.add(normalized["primary_cta"]["text"])
        body_hash = sha256_file(variant_path)
        normalized.update(
            {
                "original_variant_path": str(variant_path),
                "body_sha256": body_hash,
                "normalized_body_sha256": hashlib.sha256(
                    normalized_risk_text(body).encode("utf-8")
                ).hexdigest(),
            }
        )
        target_specs.append(normalized)
        variant_sources.append((variant_path, body))
    orders = [item["order"] for item in target_specs]
    if len(orders) != len(set(orders)):
        raise CampaignError("Each target must have a unique execution order")
    ordered = sorted(zip(target_specs, variant_sources), key=lambda pair: pair[0]["order"])
    target_specs = [item[0] for item in ordered]
    variant_sources = [item[1] for item in ordered]
    cooldown_seconds = intake.get("cooldown_seconds", 300)
    if not isinstance(cooldown_seconds, int) or isinstance(cooldown_seconds, bool) or not 0 <= cooldown_seconds <= 86400:
        raise CampaignError("cooldown_seconds must be an integer from 0 to 86400")
    hashes = [item["body_sha256"] for item in target_specs]
    if len(hashes) != len(set(hashes)):
        raise CampaignError("Exact duplicate platform variants are not allowed")
    for index, (_left_path, left_body) in enumerate(variant_sources):
        for _right_path, right_body in variant_sources[index + 1 :]:
            if similarity(left_body, right_body) >= 0.92:
                raise CampaignError("Platform variants are too similar for safe distribution")

    definition = definition_payload(campaign_id, intake, master_hash, target_specs)
    definition_hash = sha256_json(definition)
    routes = []
    for index, spec in enumerate(target_specs):
        route = {
            **spec,
            "stored_variant_path": f"platforms/{spec['platform']}/variant.md",
            "state": "checks_passed" if index == 0 else "waiting_previous",
            "attempts": 0,
            "receipt": None,
            "preview_verification": None,
            "last_failure": None,
            "dry_run": None,
            "next_retry_at": None,
            "completed_at": None,
            "idempotency_key": hashlib.sha256(
                f"{campaign_id}\0{spec['platform']}\0{spec['body_sha256']}".encode("utf-8")
            ).hexdigest(),
        }
        route["route_contract_sha256"] = route_contract_sha256(route)
        routes.append(route)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "campaign_id": campaign_id,
        "name": intake["name"],
        "brand": intake["brand"],
        "created_at": now_iso(),
        "definition_sha256": definition_hash,
        "material_library": str(material_library),
        "materials": materials,
        "contract": contract,
        "master": {
            "original_path": str(master_path),
            "stored_path": "master.md",
            "sha256": master_hash,
        },
        "routes": routes,
        "draft_approvals": {},
        "execution_policy": {
            "mode": "serial",
            "cooldown_seconds": cooldown_seconds,
            "active_platform": routes[0]["platform"],
            "next_eligible_at": None,
        },
        "campaign_state": "ready_for_draft_approval",
        "public_publication_supported": False,
        "manifest_revision": 1,
    }
    workspace = workspace.expanduser().resolve()
    with file_lock(workspace / ".distribution.lock"):
        directory = campaign_path(workspace, campaign_id)
        existing_path = directory / "campaign.json"
        if existing_path.exists():
            existing = read_json(existing_path)
            if existing.get("definition_sha256") == definition_hash:
                return {"result": "existing", "campaign_id": campaign_id, "definition_sha256": definition_hash}
            raise CampaignError(f"Campaign {campaign_id} already exists with a different definition")
        duplicate_errors = cross_campaign_duplicates(workspace, campaign_id, routes)
        if duplicate_errors:
            raise CampaignError("; ".join(duplicate_errors))
        directory.mkdir(parents=True, exist_ok=False)
        try:
            with file_lock(directory / ".campaign.lock"):
                shutil.copy2(master_path, safe_campaign_file(directory, "master.md", "master output"))
                for spec, (variant_path, _body) in zip(target_specs, variant_sources):
                    platform_dir = safe_campaign_file(
                        directory, f"platforms/{spec['platform']}", f"{spec['platform']}.output_directory"
                    )
                    platform_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(variant_path, platform_dir / "variant.md")
                atomic_write_json(existing_path, manifest)
                append_event(directory, {"event": "campaign_created", "definition_sha256": definition_hash})
                report = validate_campaign(workspace, campaign_id)
                if not report["valid"]:
                    raise CampaignError("Created campaign failed validation: " + "; ".join(report["errors"]))
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
    return {
        "result": "created",
        "campaign_id": campaign_id,
        "definition_sha256": definition_hash,
        "route_count": len(routes),
        "warnings": report["warnings"],
    }


def validate_campaign(workspace: Path, campaign_id: str) -> dict[str, Any]:
    directory = campaign_path(workspace, campaign_id)
    manifest = read_json(directory / "campaign.json")
    errors: list[str] = []
    warnings: list[str] = []
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append("Unsupported schema_version")
    if manifest.get("public_publication_supported") is not False:
        errors.append("This version must not support public publication")
    try:
        validate_contract(manifest.get("contract") or {})
    except CampaignError as exc:
        errors.append(str(exc))
    try:
        material_library = ensure_nonprivate_path(Path(manifest.get("material_library", "")), "material_library")
        errors.extend(validate_material_refs(material_library, manifest.get("materials") or []))
    except CampaignError as exc:
        errors.append(str(exc))
    master = manifest.get("master") or {}
    try:
        master_file = safe_campaign_file(directory, master.get("stored_path", ""), "master.stored_path")
    except CampaignError as exc:
        errors.append(str(exc))
        master_file = directory / "__invalid_master__"
    if not master_file.is_file():
        errors.append("Stored master draft is missing")
    elif sha256_file(master_file) != master.get("sha256"):
        errors.append("Stored master draft hash mismatch")
    else:
        master_body = master_file.read_text(encoding="utf-8")
        required_disclosure = ((manifest.get("contract") or {}).get("relationship_disclosure") or {}).get("text")
        if ((manifest.get("contract") or {}).get("relationship_disclosure") or {}).get("required") and required_disclosure not in visible_body(master_body):
            errors.append("Stored master draft is missing the required relationship disclosure")
        normalized_master = normalized_risk_text(master_body)
        for excluded_claim in (manifest.get("contract") or {}).get("excluded_claims", []):
            if normalized_risk_text(excluded_claim) in normalized_master:
                errors.append(f"Stored master draft contains excluded claim text: {excluded_claim}")
    routes = manifest.get("routes", [])
    if not isinstance(routes, list) or len(routes) < 2:
        errors.append("Campaign must contain at least two routes")
        routes = [] if not isinstance(routes, list) else routes
    route_platforms = [
        route.get("platform") for route in routes if isinstance(route, dict) and isinstance(route.get("platform"), str)
    ]
    if len(route_platforms) != len(routes) or sorted(route_platforms) != sorted(
        (manifest.get("contract") or {}).get("target_platforms", [])
    ):
        errors.append("Route platforms do not match the campaign contract")
    policy = manifest.get("execution_policy") or {}
    if policy.get("mode") != "serial":
        errors.append("execution_policy.mode must be serial")
    cooldown_seconds = policy.get("cooldown_seconds")
    if not isinstance(cooldown_seconds, int) or isinstance(cooldown_seconds, bool) or not 0 <= cooldown_seconds <= 86400:
        errors.append("execution_policy.cooldown_seconds must be 0..86400")
    ordered_routes = sorted(routes, key=lambda route: route.get("order", 0))
    if len({route.get("order") for route in ordered_routes}) != len(ordered_routes):
        errors.append("Route execution order must be unique")
    active_platform = policy.get("active_platform")
    active_index = next(
        (index for index, route in enumerate(ordered_routes) if route.get("platform") == active_platform),
        None,
    )
    if active_index is None:
        errors.append("Serial campaign active_platform does not resolve")
    else:
        for index, route in enumerate(ordered_routes):
            state = route.get("state")
            if index < active_index and state not in {"draft_verified", "cancelled"}:
                errors.append(f"{route.get('platform')}: prior serial route is not complete")
            if index > active_index and state != "waiting_previous":
                errors.append(f"{route.get('platform')}: future serial route must wait for the previous platform")
            if state == "waiting_previous" and any(
                route.get(field) for field in ("dry_run", "receipt", "preview_verification")
            ):
                errors.append(f"{route.get('platform')}: waiting route contains execution artifacts")
            if state == "waiting_previous" and route.get("platform") in (manifest.get("draft_approvals") or {}):
                errors.append(f"{route.get('platform')}: waiting route cannot have draft approval")
    route_bodies: list[tuple[str, str, str]] = []
    cta_texts: set[str] = set()
    for route in routes:
        platform = route.get("platform")
        if platform not in ADAPTERS:
            errors.append(f"Unsupported route platform: {platform}")
            continue
        if route.get("state") not in ROUTE_STATES:
            errors.append(f"{platform}: invalid state {route.get('state')}")
        if route.get("adapter_skill") != ADAPTERS[platform]:
            errors.append(f"{platform}: adapter mismatch")
        if route.get("adapter_status") != TRUSTED_ADAPTER_STATUS[platform]:
            errors.append(f"{platform}: untrusted adapter status")
        try:
            variant_file = safe_campaign_file(
                directory, route.get("stored_variant_path", ""), f"{platform}.stored_variant_path"
            )
        except CampaignError as exc:
            errors.append(str(exc))
            continue
        if not variant_file.is_file():
            errors.append(f"{platform}: stored variant missing")
            continue
        digest = sha256_file(variant_file)
        if digest != route.get("body_sha256"):
            errors.append(f"{platform}: stored variant hash mismatch; approval and receipt are stale")
        body = variant_file.read_text(encoding="utf-8")
        normalized_digest = hashlib.sha256(normalized_risk_text(body).encode("utf-8")).hexdigest()
        if normalized_digest != route.get("normalized_body_sha256"):
            errors.append(f"{platform}: normalized body hash mismatch")
        route_bodies.append((platform, digest, body))
        cta_text = (route.get("primary_cta") or {}).get("text")
        disclosure = route.get("relationship_disclosure")
        public_body = visible_body(body)
        if not cta_text or cta_text not in public_body:
            errors.append(f"{platform}: primary CTA missing from stored body")
        if cta_text and cta_uses_external_link(body, cta_text):
            errors.append(f"{platform}: primary CTA uses an external link")
        if not disclosure or disclosure not in public_body:
            errors.append(f"{platform}: disclosure missing from stored body")
        destination = (route.get("primary_cta") or {}).get("destination")
        if not isinstance(destination, str) or not destination.strip() or re.match(r"https?://", destination, re.IGNORECASE):
            errors.append(f"{platform}: CTA destination must stay inside the platform")
        required_disclosure = ((manifest.get("contract") or {}).get("relationship_disclosure") or {}).get("text")
        if disclosure != required_disclosure:
            errors.append(f"{platform}: disclosure differs from campaign contract")
        normalized_body = normalized_risk_text(body)
        for excluded_claim in (manifest.get("contract") or {}).get("excluded_claims", []):
            if normalized_risk_text(excluded_claim) in normalized_body:
                errors.append(f"{platform}: excluded claim text is present: {excluded_claim}")
        if cta_text in cta_texts:
            errors.append("Platform-native CTA text is duplicated")
        cta_texts.add(cta_text)
        quality = route.get("quality_gate") or {}
        if quality.get("score", 0) < 9 or quality.get("blocking_failures"):
            errors.append(f"{platform}: Conpera quality gate failed")
        current_contract_hash = route_contract_sha256(route)
        if route.get("route_contract_sha256") != current_contract_hash:
            errors.append(f"{platform}: route contract metadata changed after review")
        approval = (manifest.get("draft_approvals") or {}).get(platform)
        if route.get("state") in {"draft_queued", "draft_saved", "draft_verified", "retry_wait"}:
            if route.get("adapter_status") not in {"active", "draft_test_ready"}:
                errors.append(f"{platform}: scaffold adapter cannot enter a real draft state")
            if not approval or approval.get("variant_sha256") != route.get("body_sha256"):
                errors.append(f"{platform}: draft state lacks hash-bound draft approval")
            elif approval.get("account_alias") != route.get("account_alias"):
                errors.append(f"{platform}: draft approval account mismatch")
            else:
                if approval.get("action") != "save_draft_only" or approval.get("platform") != platform:
                    errors.append(f"{platform}: malformed draft approval")
                if approval.get("route_contract_sha256") != current_contract_hash:
                    errors.append(f"{platform}: approval is not bound to current route metadata")
                if not isinstance(approval.get("actor"), str) or not approval["actor"].strip():
                    errors.append(f"{platform}: approval actor is missing")
                try:
                    approved_at = parse_time(approval.get("approved_at"), f"{platform}.approval.approved_at")
                    expires_at = parse_time(approval.get("expires_at"), f"{platform}.approval.expires_at")
                    if expires_at <= approved_at:
                        errors.append(f"{platform}: approval expiry must follow approval time")
                except CampaignError as exc:
                    errors.append(str(exc))
            if not route.get("dry_run") or route["dry_run"].get("variant_sha256") != route.get("body_sha256"):
                errors.append(f"{platform}: draft state lacks a current dry run")
            else:
                handoff = safe_campaign_file(
                    directory, f"handoffs/{platform}-save-draft.json", f"{platform}.handoff"
                )
                if not handoff.is_file() or sha256_file(handoff) != route["dry_run"].get("work_order_sha256"):
                    errors.append(f"{platform}: dry-run work order is missing or changed")
            if approval and route.get("state") in {"draft_queued", "retry_wait"}:
                try:
                    if datetime.now(timezone.utc) > parse_time(
                        approval.get("expires_at"), f"{platform}.approval.expires_at"
                    ):
                        errors.append(f"{platform}: draft approval has expired")
                except CampaignError as exc:
                    errors.append(str(exc))
        receipt = route.get("receipt")
        if route.get("state") in {"draft_saved", "draft_verified"} and not receipt:
            errors.append(f"{platform}: {route.get('state')} requires a saved-draft receipt")
        if receipt:
            if receipt.get("variant_sha256") != route.get("body_sha256"):
                errors.append(f"{platform}: draft receipt variant hash mismatch")
            try:
                screenshot = safe_campaign_file(
                    directory,
                    receipt.get("screenshot_stored_path", ""),
                    f"{platform}.receipt.screenshot_stored_path",
                )
            except CampaignError as exc:
                errors.append(str(exc))
                screenshot = directory / "__invalid_screenshot__"
            if not screenshot.is_file():
                errors.append(f"{platform}: draft receipt screenshot missing")
            elif sha256_file(screenshot) != receipt.get("screenshot_sha256"):
                errors.append(f"{platform}: draft receipt screenshot hash mismatch")
            elif not is_image_file(screenshot):
                errors.append(f"{platform}: draft receipt screenshot is not a valid image")
            if not (receipt.get("draft_id") or receipt.get("editor_url")):
                errors.append(f"{platform}: draft receipt requires draft_id or editor_url")
            if receipt.get("account_alias") != route.get("account_alias"):
                errors.append(f"{platform}: receipt account mismatch")
            if receipt.get("review_status") != "saved":
                errors.append(f"{platform}: receipt review_status must be saved")
            if receipt.get("final_publication_performed") is not False:
                errors.append(f"{platform}: draft-only receipt cannot report public publication")
            if approval:
                try:
                    if parse_time(receipt.get("saved_at"), f"{platform}.receipt.saved_at") > parse_time(
                        approval.get("expires_at"), f"{platform}.approval.expires_at"
                    ):
                        errors.append(f"{platform}: receipt was recorded after approval expiry")
                except CampaignError as exc:
                    errors.append(str(exc))
        preview = route.get("preview_verification")
        if route.get("state") == "draft_verified":
            if not preview:
                errors.append(f"{platform}: verified draft lacks preview verification")
            elif receipt and (
                preview.get("variant_sha256") != receipt.get("variant_sha256")
                or preview.get("screenshot_sha256") != receipt.get("screenshot_sha256")
            ):
                errors.append(f"{platform}: preview verification is not bound to the receipt")
            try:
                parse_time(route.get("completed_at"), f"{platform}.completed_at")
            except CampaignError as exc:
                errors.append(str(exc))
        if route.get("state") == "retry_wait":
            if (route.get("last_failure") or {}).get("kind") != "transient":
                errors.append(f"{platform}: retry_wait requires a transient failure")
            try:
                parse_time(route.get("next_retry_at"), f"{platform}.next_retry_at")
            except CampaignError as exc:
                errors.append(str(exc))
    hashes = [digest for _platform, digest, _body in route_bodies]
    if len(hashes) != len(set(hashes)):
        errors.append("Exact duplicate platform variants are not allowed")
    for index, (left_platform, _left_hash, left_body) in enumerate(route_bodies):
        for right_platform, _right_hash, right_body in route_bodies[index + 1 :]:
            score = similarity(left_body, right_body)
            if score >= 0.92:
                errors.append(f"Variants too similar {left_platform}/{right_platform}: {score:.3f}")
            elif score >= 0.75:
                warnings.append(f"High variant similarity {left_platform}/{right_platform}: {score:.3f}")
    errors.extend(cross_campaign_duplicates(workspace, campaign_id, manifest.get("routes", [])))
    if active_index is not None and ordered_routes[active_index].get("state") == "draft_verified":
        has_waiting = any(route.get("state") == "waiting_previous" for route in ordered_routes)
        next_eligible_at = policy.get("next_eligible_at")
        if has_waiting:
            try:
                parse_time(next_eligible_at, "execution_policy.next_eligible_at")
            except CampaignError as exc:
                errors.append(str(exc))
        elif next_eligible_at is not None:
            errors.append("Completed serial campaign must not retain next_eligible_at")
    derived = derive_campaign_state(manifest)
    if manifest.get("campaign_state") != derived:
        errors.append(f"campaign_state {manifest.get('campaign_state')} != derived {derived}")
    return {
        "valid": not errors,
        "campaign_id": campaign_id,
        "campaign_state": derived,
        "route_count": len(manifest.get("routes", [])),
        "errors": errors,
        "warnings": warnings,
    }


def save_manifest(workspace: Path, manifest: dict[str, Any]) -> None:
    manifest["campaign_state"] = derive_campaign_state(manifest)
    manifest["manifest_revision"] = int(manifest.get("manifest_revision", 0)) + 1
    atomic_write_json(manifest_path(workspace, manifest["campaign_id"]), manifest)


def route_dry_run(workspace: Path, campaign_id: str) -> dict[str, Any]:
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        report = validate_campaign(workspace, campaign_id)
        if not report["valid"]:
            raise CampaignError("Campaign validation failed: " + "; ".join(report["errors"]))
        route = get_active_route(manifest)
        if route["state"] not in {"checks_passed", "draft_queued"}:
            raise CampaignError(
                f"Active platform {route['platform']} is {route['state']}; complete or advance it before routing"
            )
        work_order = {
            "schema_version": SCHEMA_VERSION,
            "campaign_id": campaign_id,
            "generated_at": now_iso(),
            "mode": "draft_only",
            "action": "save_draft",
            "execution_authorized": False,
            "final_publication_allowed": False,
            "platform": route["platform"],
            "adapter_skill": route["adapter_skill"],
            "adapter_status": route["adapter_status"],
            "account_alias": route.get("account_alias"),
            "idempotency_key": route["idempotency_key"],
            "route_contract_sha256": route_contract_sha256(route),
            "variant": {
                "path": str(directory / route["stored_variant_path"]),
                "sha256": route["body_sha256"],
                "title": route["title"],
                "relationship_disclosure": route["relationship_disclosure"],
                "primary_cta": route["primary_cta"],
                "adaptation_notes": route["adaptation_notes"],
                "quality_gate": route["quality_gate"],
            },
            "materials": manifest["materials"],
            "campaign_contract": manifest["contract"],
            "required_receipt": [
                "account_alias",
                "draft_id_or_editor_url",
                "saved_at",
                "variant_sha256",
                "screenshot_path",
                "screenshot_sha256",
                "review_status",
            ],
            "next_action": "Review this dry run; explicit draft approval is required before browser execution",
        }
        output = safe_campaign_file(
            directory,
            f"handoffs/{route['platform']}-save-draft.json",
            f"{route['platform']}.handoff",
        )
        atomic_write_json(output, work_order)
        route["dry_run"] = {
            "generated_at": work_order["generated_at"],
            "variant_sha256": route["body_sha256"],
            "work_order_sha256": sha256_file(output),
            "route_contract_sha256": route_contract_sha256(route),
            "execution_authorized": False,
        }
        save_manifest(workspace, manifest)
        append_event(directory, {"event": "draft_route_dry_run", "platform": route["platform"]})
    return {
        "campaign_id": campaign_id,
        "mode": "draft_only",
        "final_publication_allowed": False,
        "active_platform": route["platform"],
        "work_orders": [str(output)],
        "warnings": report["warnings"],
    }


def approve_drafts(
    workspace: Path,
    campaign_id: str,
    actor: str,
    reason: str,
    platform: str,
    ttl_minutes: int = 60,
    acknowledge_warnings: bool = False,
) -> dict[str, Any]:
    if platform not in ADAPTERS:
        raise CampaignError(f"Unsupported platform: {platform}")
    if ttl_minutes < 5 or ttl_minutes > 1440:
        raise CampaignError("Draft approval TTL must be 5..1440 minutes")
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        report = validate_campaign(workspace, campaign_id)
        renewable_errors = {f"{platform}: draft approval has expired"}
        blocking_errors = [item for item in report["errors"] if item not in renewable_errors]
        if blocking_errors:
            raise CampaignError("Campaign validation failed: " + "; ".join(blocking_errors))
        if report["warnings"] and not acknowledge_warnings:
            raise CampaignError("Campaign warnings require explicit acknowledgement: " + "; ".join(report["warnings"]))
        approved_at = datetime.now(timezone.utc).replace(microsecond=0)
        expires_at = approved_at + timedelta(minutes=ttl_minutes)
        approvals = manifest.setdefault("draft_approvals", {})
        route = get_route(manifest, platform)
        if route["adapter_status"] not in {"active", "draft_test_ready"}:
            raise CampaignError(f"{platform} adapter is {route['adapter_status']}; only dry-run routing is allowed")
        if route is not get_active_route(manifest):
            raise CampaignError(f"{platform} is waiting; only the active platform may be approved")
        old_approval = approvals.get(platform)
        renewal = route["state"] == "draft_queued" and old_approval is not None
        if route["state"] not in {"checks_passed", "draft_queued"}:
            raise CampaignError(f"{platform} is not ready for draft approval")
        if renewal and datetime.now(timezone.utc) <= parse_time(
            old_approval.get("expires_at"), f"{platform}.approval.expires_at"
        ):
            raise CampaignError(f"{platform} already has an unexpired draft approval")
        current_contract_hash = route_contract_sha256(route)
        if (
            not route.get("dry_run")
            or route["dry_run"].get("variant_sha256") != route["body_sha256"]
            or route["dry_run"].get("route_contract_sha256") != current_contract_hash
        ):
            raise CampaignError(f"{platform} requires a current dry-run work order before approval")
        account_alias = require_string(route.get("account_alias"), f"{platform}.account_alias")
        if route.get("not_before") and approved_at < parse_time(route["not_before"], f"{platform}.not_before"):
            raise CampaignError(f"{platform} cannot be queued before {route['not_before']}")
        approval = {
            "action": "save_draft_only",
            "platform": platform,
            "account_alias": account_alias,
            "variant_sha256": route["body_sha256"],
            "route_contract_sha256": current_contract_hash,
            "actor": require_string(actor, "actor"),
            "approved_at": approved_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "reason": require_string(reason, "reason"),
            "warnings_acknowledged": bool(acknowledge_warnings),
            "final_publication_allowed": False,
        }
        approvals[platform] = approval
        route["state"] = "draft_queued"
        save_manifest(workspace, manifest)
        append_event(directory, {"event": "draft_approved", "actor": actor, "platform": platform})
        return {"campaign_id": campaign_id, "campaign_state": manifest["campaign_state"], "approval": approval}


def get_route(manifest: dict[str, Any], platform: str) -> dict[str, Any]:
    route = next((item for item in manifest.get("routes", []) if item.get("platform") == platform), None)
    if not route:
        raise CampaignError(f"Platform route not found: {platform}")
    return route


def record_draft(
    workspace: Path,
    campaign_id: str,
    platform: str,
    account_alias: str,
    draft_id: str | None,
    editor_url: str | None,
    screenshot_path: Path,
    review_status: str,
) -> dict[str, Any]:
    if review_status != "saved":
        raise CampaignError("review_status must be saved")
    screenshot = ensure_nonprivate_path(screenshot_path, "screenshot")
    if not screenshot.is_file() or not is_image_file(screenshot):
        raise CampaignError("A valid PNG/JPEG/WebP saved-draft screenshot is required")
    if not draft_id and not editor_url:
        raise CampaignError("draft_id or editor_url is required")
    validate_editor_url(editor_url)
    supplied_account = require_string(account_alias, "account_alias")
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        validation = validate_campaign(workspace, campaign_id)
        if not validation["valid"]:
            raise CampaignError("Campaign validation failed: " + "; ".join(validation["errors"]))
        route = get_route(manifest, platform)
        if route is not get_active_route(manifest):
            raise CampaignError(f"{platform} is waiting; finish the active platform first")
        if route["adapter_status"] not in {"active", "draft_test_ready"}:
            raise CampaignError(f"{platform} adapter is not authorized for a real draft save")
        if route["state"] != "draft_queued":
            raise CampaignError(f"{platform} must be draft_queued before recording a saved draft")
        approval = (manifest.get("draft_approvals") or {}).get(platform)
        if not approval:
            raise CampaignError(f"{platform} has no draft approval")
        if approval.get("account_alias") != supplied_account or route.get("account_alias") != supplied_account:
            raise CampaignError("Draft receipt account does not match the approved account alias")
        if approval.get("route_contract_sha256") != route_contract_sha256(route):
            raise CampaignError("Draft approval does not match the current route metadata")
        saved_at = datetime.now(timezone.utc).replace(microsecond=0)
        if saved_at > parse_time(approval.get("expires_at"), f"{platform}.approval.expires_at"):
            raise CampaignError("Draft approval expired before the receipt was recorded")
        variant_file = safe_campaign_file(
            directory, route["stored_variant_path"], f"{platform}.stored_variant_path"
        )
        current_hash = sha256_file(variant_file)
        if approval.get("variant_sha256") != current_hash or route["body_sha256"] != current_hash:
            raise CampaignError("Variant changed after approval; create a new reviewed campaign definition")
        receipt_dir = safe_campaign_file(directory, "receipts", "receipts directory")
        receipt_dir.mkdir(parents=True, exist_ok=True)
        stored_screenshot = receipt_dir / f"{platform}-draft{screenshot.suffix.lower()}"
        fd, temp_name = tempfile.mkstemp(prefix=f".{platform}-draft.", suffix=screenshot.suffix.lower(), dir=receipt_dir)
        os.close(fd)
        try:
            shutil.copy2(screenshot, temp_name)
            os.replace(temp_name, stored_screenshot)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        receipt = {
            "platform": platform,
            "account_alias": supplied_account,
            "draft_id": draft_id,
            "editor_url": editor_url,
            "saved_at": saved_at.isoformat(),
            "variant_sha256": current_hash,
            "screenshot_original_path": str(screenshot),
            "screenshot_stored_path": stored_screenshot.relative_to(directory).as_posix(),
            "screenshot_sha256": sha256_file(stored_screenshot),
            "review_status": "saved",
            "final_publication_performed": False,
        }
        route["receipt"] = receipt
        route["state"] = "draft_saved"
        save_manifest(workspace, manifest)
        atomic_write_json(receipt_dir / f"{platform}-draft.json", receipt)
        append_event(directory, {"event": "draft_saved", "platform": platform, "variant_sha256": current_hash})
        return {"campaign_id": campaign_id, "platform": platform, "state": route["state"], "receipt": receipt}


def verify_preview(workspace: Path, campaign_id: str, platform: str, reviewer: str, notes: str) -> dict[str, Any]:
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        route = get_route(manifest, platform)
        if route is not get_active_route(manifest):
            raise CampaignError(f"{platform} is waiting; finish the active platform first")
        if route["state"] != "draft_saved" or not route.get("receipt"):
            raise CampaignError(f"{platform} requires a saved-draft receipt before preview verification")
        receipt = route["receipt"]
        if receipt.get("final_publication_performed") is not False:
            raise CampaignError("Draft receipt indicates an unsupported public publication action")
        variant_file = safe_campaign_file(
            directory, route["stored_variant_path"], f"{platform}.stored_variant_path"
        )
        screenshot = safe_campaign_file(
            directory,
            receipt["screenshot_stored_path"],
            f"{platform}.receipt.screenshot_stored_path",
        )
        if sha256_file(variant_file) != receipt["variant_sha256"]:
            raise CampaignError("Variant changed after draft save")
        if not screenshot.is_file() or sha256_file(screenshot) != receipt["screenshot_sha256"]:
            raise CampaignError("Saved-draft screenshot is missing or changed")
        route["preview_verification"] = {
            "reviewer": require_string(reviewer, "reviewer"),
            "verified_at": now_iso(),
            "notes": require_string(notes, "notes"),
            "variant_sha256": receipt["variant_sha256"],
            "screenshot_sha256": receipt["screenshot_sha256"],
            "final_publication_performed": False,
        }
        completed_at = datetime.now(timezone.utc).replace(microsecond=0)
        route["state"] = "draft_verified"
        route["completed_at"] = completed_at.isoformat()
        remaining = [
            item for item in sorted(manifest["routes"], key=lambda item: item["order"])
            if item["state"] == "waiting_previous"
        ]
        policy = manifest["execution_policy"]
        policy["next_eligible_at"] = (
            completed_at + timedelta(seconds=policy["cooldown_seconds"])
        ).isoformat() if remaining else None
        save_manifest(workspace, manifest)
        append_event(directory, {"event": "preview_verified", "platform": platform, "reviewer": reviewer})
        return {
            "campaign_id": campaign_id,
            "platform": platform,
            "state": route["state"],
            "campaign_state": manifest["campaign_state"],
            "next_eligible_at": policy["next_eligible_at"],
        }


def advance_serial(workspace: Path, campaign_id: str) -> dict[str, Any]:
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        validation = validate_campaign(workspace, campaign_id)
        if not validation["valid"]:
            raise CampaignError("Campaign validation failed: " + "; ".join(validation["errors"]))
        current = get_active_route(manifest)
        if current["state"] != "draft_verified":
            raise CampaignError(
                f"Active platform {current['platform']} is not fully verified; current state is {current['state']}"
            )
        waiting = [
            route for route in sorted(manifest["routes"], key=lambda item: item["order"])
            if route["state"] == "waiting_previous"
        ]
        if not waiting:
            return {
                "campaign_id": campaign_id,
                "campaign_state": "drafts_complete",
                "active_platform": current["platform"],
                "advanced": False,
            }
        eligible_at = parse_time(
            manifest["execution_policy"].get("next_eligible_at"),
            "execution_policy.next_eligible_at",
        )
        now = datetime.now(timezone.utc)
        if now < eligible_at:
            remaining = int((eligible_at - now).total_seconds()) + 1
            raise CampaignError(f"Serial cooldown is still active for {remaining} seconds")
        next_route = waiting[0]
        next_route["state"] = "checks_passed"
        manifest["execution_policy"]["active_platform"] = next_route["platform"]
        manifest["execution_policy"]["next_eligible_at"] = None
        save_manifest(workspace, manifest)
        append_event(
            directory,
            {
                "event": "serial_route_advanced",
                "from_platform": current["platform"],
                "to_platform": next_route["platform"],
            },
        )
        return {
            "campaign_id": campaign_id,
            "campaign_state": manifest["campaign_state"],
            "active_platform": next_route["platform"],
            "advanced": True,
        }


def record_failure(workspace: Path, campaign_id: str, platform: str, kind: str, stage: str, reason: str) -> dict[str, Any]:
    if kind not in {"transient", "permanent", "ambiguous"}:
        raise CampaignError("Failure kind must be transient, permanent, or ambiguous")
    if stage not in FAILURE_STAGES:
        raise CampaignError(f"Failure stage must be one of {sorted(FAILURE_STAGES)}; public final clicks are unsupported")
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        route = get_route(manifest, platform)
        if route["state"] != "draft_queued":
            raise CampaignError(f"Failures can be recorded only for draft_queued routes, found {route['state']}")
        route["attempts"] += 1
        failure = {"at": now_iso(), "kind": kind, "stage": stage, "reason": require_string(reason, "reason"), "attempt": route["attempts"]}
        route["last_failure"] = failure
        route["next_retry_at"] = None
        if kind == "ambiguous":
            route["state"] = "reconcile_required"
        elif kind == "permanent":
            route["state"] = "blocked"
        elif route["attempts"] >= route["retry_policy"]["max_attempts"]:
            route["state"] = "failed"
        else:
            delay = route["retry_policy"]["backoff_seconds"][route["attempts"] - 1]
            route["next_retry_at"] = (
                datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=delay)
            ).isoformat()
            route["state"] = "retry_wait"
        save_manifest(workspace, manifest)
        append_event(directory, {"event": "route_failure", "platform": platform, **failure, "new_state": route["state"]})
        return {"campaign_id": campaign_id, "platform": platform, "state": route["state"], "attempts": route["attempts"], "next_retry_at": route["next_retry_at"]}


def retry_route(workspace: Path, campaign_id: str, platform: str) -> dict[str, Any]:
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        route = get_route(manifest, platform)
        if route["state"] != "retry_wait":
            raise CampaignError(f"Only retry_wait routes can be retried, found {route['state']}")
        approval = (manifest.get("draft_approvals") or {}).get(platform)
        if not approval or approval.get("variant_sha256") != route["body_sha256"]:
            raise CampaignError("Draft approval is missing or stale")
        if datetime.now(timezone.utc) < parse_time(route.get("next_retry_at"), f"{platform}.next_retry_at"):
            raise CampaignError(f"Retry backoff has not elapsed: {route['next_retry_at']}")
        if datetime.now(timezone.utc) > parse_time(approval.get("expires_at"), f"{platform}.approval.expires_at"):
            raise CampaignError("Draft approval expired before retry")
        route["state"] = "draft_queued"
        route["next_retry_at"] = None
        save_manifest(workspace, manifest)
        append_event(directory, {"event": "route_requeued", "platform": platform, "attempts": route["attempts"]})
        return {"campaign_id": campaign_id, "platform": platform, "state": route["state"], "attempts": route["attempts"]}


def write_report(workspace: Path, campaign_id: str) -> dict[str, Any]:
    with locked_campaign(workspace, campaign_id) as (directory, manifest):
        validation = validate_campaign(workspace, campaign_id)
        lines = [
        f"# Approval Report: {manifest['name']}",
        "",
        f"- Campaign: `{campaign_id}`",
        f"- State: `{validation['campaign_state']}`",
        "- Public publication supported: `false`",
        f"- Validation: `{'pass' if validation['valid'] else 'fail'}`",
        "",
        "## Platform Routes",
        "",
        "| Platform | Adapter | Adapter status | Route state | CTA destination | Draft receipt |",
        "| --- | --- | --- | --- | --- | --- |",
        ]
        for route in manifest["routes"]:
            lines.append(
            f"| {route['platform']} | `{route['adapter_skill']}` | {route['adapter_status']} | {route['state']} | "
            f"{route['primary_cta']['destination']} | {'yes' if route.get('receipt') else 'no'} |"
            )
        lines.extend(["", "## Differences", ""])
        for route in manifest["routes"]:
            lines.append(f"- **{route['platform']}**: {route['adaptation_notes']}")
        lines.extend(["", "## Risks", ""])
        risks = validation["errors"] + validation["warnings"]
        if risks:
            lines.extend(f"- {item}" for item in risks)
        else:
            lines.append("- No manifest-level blocking issue; platform editor review is still required.")
        lines.extend(["", "## Next Action", ""])
        if validation["campaign_state"] == "ready_for_draft_approval":
            lines.append("Process only the active platform: review its dry run, then approve its draft save.")
        elif validation["campaign_state"] == "draft_queued":
            lines.append("Save and verify only the active platform draft. Do not start another platform.")
        elif validation["campaign_state"] == "draft_saved":
            lines.append("Verify the active platform preview before marking its draft stage complete.")
        elif validation["campaign_state"] == "cooldown":
            lines.append("Wait until next_eligible_at, then run advance to unlock exactly one next platform.")
        elif validation["campaign_state"] == "drafts_complete":
            lines.append("All platform draft stages are complete in serial order.")
        else:
            lines.append("Resolve blocked or ambiguous routes before any further platform action.")
        path = directory / "approval-report.md"
        atomic_write_text(path, "\n".join(lines) + "\n")
        return {"campaign_id": campaign_id, "report_path": str(path), "validation": validation}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create")
    create.add_argument("--workspace", type=Path, required=True)
    create.add_argument("--input", type=Path, required=True)

    validate = subparsers.add_parser("validate")
    validate.add_argument("--workspace", type=Path, required=True)
    validate.add_argument("--campaign-id", required=True)

    route = subparsers.add_parser("route")
    route.add_argument("--workspace", type=Path, required=True)
    route.add_argument("--campaign-id", required=True)
    route.add_argument("--dry-run", action="store_true", required=True)

    approve = subparsers.add_parser("approve-drafts")
    approve.add_argument("--workspace", type=Path, required=True)
    approve.add_argument("--campaign-id", required=True)
    approve.add_argument("--actor", required=True)
    approve.add_argument("--reason", required=True)
    approve.add_argument("--platform", choices=sorted(ADAPTERS), required=True)
    approve.add_argument("--ttl-minutes", type=int, default=60)
    approve.add_argument("--acknowledge-warnings", action="store_true")

    record = subparsers.add_parser("record-draft")
    record.add_argument("--workspace", type=Path, required=True)
    record.add_argument("--campaign-id", required=True)
    record.add_argument("--platform", choices=sorted(ADAPTERS), required=True)
    record.add_argument("--account-alias", required=True)
    record.add_argument("--draft-id")
    record.add_argument("--editor-url")
    record.add_argument("--screenshot", type=Path, required=True)
    record.add_argument("--review-status", required=True)

    preview = subparsers.add_parser("verify-preview")
    preview.add_argument("--workspace", type=Path, required=True)
    preview.add_argument("--campaign-id", required=True)
    preview.add_argument("--platform", choices=sorted(ADAPTERS), required=True)
    preview.add_argument("--reviewer", required=True)
    preview.add_argument("--notes", required=True)

    failure = subparsers.add_parser("record-failure")
    failure.add_argument("--workspace", type=Path, required=True)
    failure.add_argument("--campaign-id", required=True)
    failure.add_argument("--platform", choices=sorted(ADAPTERS), required=True)
    failure.add_argument("--kind", choices=("transient", "permanent", "ambiguous"), required=True)
    failure.add_argument("--stage", choices=sorted(FAILURE_STAGES), required=True)
    failure.add_argument("--reason", required=True)

    retry = subparsers.add_parser("retry")
    retry.add_argument("--workspace", type=Path, required=True)
    retry.add_argument("--campaign-id", required=True)
    retry.add_argument("--platform", choices=sorted(ADAPTERS), required=True)

    advance = subparsers.add_parser("advance")
    advance.add_argument("--workspace", type=Path, required=True)
    advance.add_argument("--campaign-id", required=True)

    report = subparsers.add_parser("report")
    report.add_argument("--workspace", type=Path, required=True)
    report.add_argument("--campaign-id", required=True)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        workspace = args.workspace.expanduser().resolve()
        if args.command == "create":
            result = create_campaign(workspace, args.input.expanduser().resolve())
        elif args.command == "validate":
            result = validate_campaign(workspace, args.campaign_id)
            if not result["valid"]:
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 1
        elif args.command == "route":
            result = route_dry_run(workspace, args.campaign_id)
        elif args.command == "approve-drafts":
            result = approve_drafts(
                workspace,
                args.campaign_id,
                args.actor,
                args.reason,
                args.platform,
                args.ttl_minutes,
                args.acknowledge_warnings,
            )
        elif args.command == "record-draft":
            result = record_draft(
                workspace,
                args.campaign_id,
                args.platform,
                args.account_alias,
                args.draft_id,
                args.editor_url,
                args.screenshot,
                args.review_status,
            )
        elif args.command == "verify-preview":
            result = verify_preview(workspace, args.campaign_id, args.platform, args.reviewer, args.notes)
        elif args.command == "record-failure":
            result = record_failure(workspace, args.campaign_id, args.platform, args.kind, args.stage, args.reason)
        elif args.command == "retry":
            result = retry_route(workspace, args.campaign_id, args.platform)
        elif args.command == "advance":
            result = advance_serial(workspace, args.campaign_id)
        elif args.command == "report":
            result = write_report(workspace, args.campaign_id)
        else:
            parser.error("Unknown command")
            return 2
    except (CampaignError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
