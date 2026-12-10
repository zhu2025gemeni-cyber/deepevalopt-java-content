# Campaign Manifest Schema

## Contents

1. Input contract
2. Campaign contract
3. Evidence references
4. Master and variants
5. Route records
6. Stored layout

## Input Contract

```json
{
  "campaign_id": "claude-code-environment-governance-20260714",
  "name": "Claude Code environment governance",
  "brand": "Conpera",
  "material_library": "/absolute/path/to/content/marketing/material-library",
  "materials": [],
  "contract": {},
  "master_draft_path": "/absolute/path/to/master.md",
  "targets": []
}
```

Use lowercase letters, digits, and hyphens for `campaign_id`. Do not place credentials or account identifiers in the ID.

## Campaign Contract

Preserve these fields from `marketing-conpera-promote-zhw` exactly:

```text
reader
target_question
article_promise
conpera_role
evidence_available
primary_promotion_goal
primary_internal_cta
optional_secondary_cta
relationship_disclosure
target_platforms
excluded_claims
```

Use an object for `primary_internal_cta` with `intent` and `destination_kind`. Use an object for `relationship_disclosure` with `required` and `text`. Set `optional_secondary_cta` to null when unused.

## Evidence References

Each material reference must resolve against a `selected` or `used` material record:

```json
{
  "material_id": "mat-...",
  "revision_id": "rev-...",
  "claim_ids": ["clm-..."],
  "asset_ids": ["ast-..."]
}
```

The campaign rejects unverified/non-publishable claims and assets without reuse permission. `contract.evidence_available` must list the same material IDs.

## Master And Variants

The script copies the master and variants into the campaign directory and records exact SHA-256 hashes. Each target requires:

```json
{
  "platform": "csdn",
  "variant_path": "/absolute/path/to/csdn.md",
  "title": "Platform-native title",
  "adapter_skill": "csdn-publish-zhw",
  "adapter_status": "active",
  "account_alias": "primary-csdn",
  "primary_cta": {
    "text": "Continue with the related checklist in this CSDN column.",
    "destination": "CSDN column: Claude Code engineering"
  },
  "relationship_disclosure": "This article discusses Conpera, which I help operate.",
  "adaptation_notes": "Search-led opening and checklist structure",
  "quality_gate": {
    "score": 10,
    "blocking_failures": []
  },
  "risk_findings": []
}
```

CTA text and required disclosure must occur in the exact variant body. CTA destinations must remain inside the target platform and cannot be naked external URLs.

## Route Records

Each stored route includes platform, trusted adapter readiness, account alias, order, not-before time, body hash, CTA, disclosure, quality result, adaptation notes, state, attempt count, retry policy, dry-run receipt, saved-draft receipt, preview verification, and an idempotency key derived from campaign ID, platform, and body hash. Callers cannot promote a scaffold adapter to active in campaign input.

## Stored Layout

```text
distribution/
  campaigns/<campaign-id>/
    campaign.json
    events.jsonl
    master.md
    platforms/<platform>/variant.md
    handoffs/<platform>-save-draft.json
    receipts/<platform>-draft.json
    receipts/<platform>-draft.<image-ext>
    approval-report.md
```

`campaign.json` is authoritative. Handoffs and reports are derived audit artifacts.
