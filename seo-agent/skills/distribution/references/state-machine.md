# Distribution State Machine

## Campaign States

Campaign state is derived from route states:

```text
ready_for_draft_approval
draft_queued
partially_draft_saved
drafts_saved
awaiting_publish_approval
blocked
reconcile_required
```

The first implementation deliberately stops before public publication.

## Route States

```text
checks_passed -> draft_queued -> draft_saved -> awaiting_publish_approval
```

Failure branches:

- `retry_wait`: known transient failure before a committed public action.
- `blocked`: permanent, policy, authentication, CAPTCHA, selector, or human-review failure.
- `reconcile_required`: the platform may have committed an action, so retry could duplicate it.
- `cancelled`: explicitly removed by a human.

Do not skip `draft_saved`. A receipt must include a screenshot and exact variant hash. Preview verification re-hashes the saved variant and screenshot before moving to `awaiting_publish_approval`.

## Draft Approval

Per-platform draft approval must contain actor, timestamp, expiry, reason, exact platform, account alias, and exact variant hash. Editing a variant invalidates approval and blocks receipt recording. A scaffold adapter cannot receive this approval.

Draft approval authorizes only editor filling and saving a draft. It does not authorize a final public click.

## Retry Rules

- Retry only a known transient pre-commit failure.
- Cap attempts with the route retry policy.
- Treat authentication, CAPTCHA, policy rejection, selector drift, and missing approval as blocked, not transient.
- Treat an uncertain final click or unknown submission result as `reconcile_required`; inspect the account before any next action.
- Reuse the idempotency key for the same unchanged route. A changed body produces a new key and requires a new review.

## Future Public Publishing

A future platform adapter may add public publishing only after its own saved-draft test passes. It must require action-time human approval bound to the exact platform, variant hash, draft receipt, account alias, and requested action `publish_publicly`. This distribution skill does not provide that command.
