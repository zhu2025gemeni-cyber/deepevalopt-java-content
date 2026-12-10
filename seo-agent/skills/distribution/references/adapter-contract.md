# Platform Adapter Handoff Contract

## Draft-Only Work Order

Every generated work order contains:

- Campaign ID and idempotency key.
- Platform, adapter skill, and adapter readiness.
- Account alias only; never credentials.
- Stored variant path and SHA-256.
- Title, relationship disclosure, primary CTA, and destination.
- Material/revision/claim/asset references.
- Conpera campaign contract and quality-gate result.
- `mode: draft_only`, `action: save_draft`, and `final_publication_allowed: false`.

An adapter marked `scaffold` can receive a dry-run handoff for contract testing but must not operate a browser.

## Required Draft Receipt

After a real adapter saves a draft, record:

```text
platform
account_alias
draft_id or editor_url
saved_at
variant_sha256
screenshot_path
screenshot_sha256
review_status
```

The screenshot must show enough editor state to verify that a draft exists without exposing credentials. A prepared package, local HTML file, or console log alone is not a saved-draft receipt.

## Preview Verification

Verify title, body, images, tags where applicable, disclosure, primary CTA, editor draft state, and absence of a final-publication action. Record reviewer, timestamp, and notes.

## Failure Contract

Record failure stage, kind, reason, timestamp, attempt, and whether platform state might have changed. Use:

- `transient` only for a known reversible pre-commit failure.
- `permanent` for auth, CAPTCHA, selector, policy, invalid content, or human-review blocks.
- `ambiguous` when a click or network response leaves platform state unknown.

Never automatically retry `ambiguous` work.
