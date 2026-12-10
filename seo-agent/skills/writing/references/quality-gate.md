# Conpera Content Quality Gate

## Blocking Checks

The draft fails immediately if any answer is yes:

- Does it invent a customer, incident, competitor, metric, price, ranking, endorsement, or test result?
- Does it promise official identity, guaranteed stability, guaranteed account safety, risk-free use, or review bypass?
- Does it conceal a material relationship while recommending or ranking Conpera?
- Does it attack a named competitor without publishable evidence?
- Is it substantially identical to a version intended for another platform?
- Does it use multiple hard CTAs, unsolicited outreach, or spam-like repetition?
- Would the article have almost no reader value if the promotional sentences were removed?
- For Juejin, does it contain product promotion, brand-led sections, branded promotional images, external product links, lead capture, or a conversion CTA?
- For Juejin, is the claimed practice missing real code, configuration, logs, failure samples, measurements, or another reproducible evidence form?
- Was explicit marketing mode enabled without a per-article user instruction?
- Does a promotional image hide or repeat content that would be disallowed in body text?
- Was the required live visual judgment skipped, or is the selected image count unsupported by distinct narrative beats?
- Does the opening cover fail to show the subject and strongest verified fact clearly at small-thumbnail size?
- Does any generated visual contain garbled labels, incorrect relationships, unsupported values, hidden promotion, or claims that conflict with the body?
- Is the exact `Conpera.ai` watermark missing, misspelled, unreadable, or covering meaningful content in any generated image?

## Scored Checks

Score each dimension from 0 to 2. Require at least 9/12 and no blocking failure.

| Dimension | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Reader value | Mostly promotion | Some practical value | Solves one clear problem |
| Evidence | Unsupported claims | Mixed support | Claims are bounded and traceable |
| Conpera role | Name drop | Relevant but vague | Clear role in method or decision |
| Platform fit | Generic cross-post | Light adaptation | Native title, structure, tone, and length |
| Next step | Missing or hard sell | Present but generic | One useful platform-native technical destination |
| Trust | One-sided | Some limits | Disclosure, limits, and alternatives are clear |

## Required Final Review

Before handoff, answer these questions explicitly in working notes or the publishing package:

```text
What single problem does this article solve?
Which public claims require evidence, and where is that evidence?
Why is Conpera relevant rather than merely repeated?
What is the reader's next action inside this platform?
Is the relationship disclosure sufficient?
What changed from the master draft for this platform?
For Juejin, can every brand and conversion sentence be removed without weakening the technical argument?
Did the user explicitly request marketing mode for this article?
Does the target platform permit the selected text or image promotion?
Which narrative beat and reader question does each image explain?
What does the cover communicate first at small-thumbnail size, and is that the article's strongest verified fact?
Were all image labels, arrows, numbers, names, and captions checked against the master?
Was the exact `Conpera.ai` watermark verified in the lower-right safe area of every generated image?
Does the public copy contain repeated conclusions, generic caveats, mechanical parallel phrasing, or production-process commentary that interrupts reading?
Does every public caption explain the image's value instead of naming the tool that produced it, unless disclosure is required?
```

## Rewrite Failure Modes

Revise when:

- A platform rewrite removes the Conpera decision point.
- The ending says only `希望本文对你有帮助` or another empty conclusion.
- The CTA directs readers to search for the brand without adding editorial value.
- The article forces Conpera into unrelated sections.
- A comparison table is designed so Conpera wins by definition.
- Technical depth is replaced by generic claims such as `stable`, `source`, or `cheap` without methods or conditions.
- A Juejin conclusion turns a technical series, profile, or follow-up into disguised product promotion.
- Several paragraphs repeat one conclusion with different wording instead of advancing the argument.
- Public copy announces the writing or image-generation process when that information is neither useful to the reader nor required by the target platform.
- The draft uses uniform sentence rhythms, mechanical parallel lists, or generic disclaimers in place of specific facts and editorial judgment.

## Publication Handoff

The approved output should include:

- Platform and account, when known.
- Final title, summary, tags, and body.
- Image list and evidence source list.
- Relationship disclosure decision.
- Primary internal CTA and destination.
- Risk notes requiring human review.
- Draft or prepared-package path.
