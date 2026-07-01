# Provenance Guard — Planning

## Architecture Narrative

A single piece of text moves through the system like this:

1. A creator (or the platform on their behalf) submits text + a creator ID to `POST /submit`.
2. Flask-Limiter checks the request against the rate limit (10/min, 100/day per IP). If exceeded, the request is rejected with `429` before anything else runs.
3. The text is passed to **Signal 1** (`detection.llm_signal`), which sends it to Groq (`llama-3.3-70b-versatile`) with a structured prompt and gets back an `ai_probability` float.
4. The text is passed to **Signal 2** (`detection.stylometric_signal`), which computes sentence-length variance, type-token ratio, and punctuation density in pure Python and combines them into a structural `ai_probability` float.
5. `scoring.combine_scores` weights and combines the two signal scores into a single `confidence` value (0–1).
6. `scoring.classify` maps `confidence` to one of three attribution categories using asymmetric thresholds (see "Uncertainty representation" below).
7. `labels.generate_label` renders the category + confidence into the exact transparency label text shown to a reader.
8. Everything (content_id, both raw signal scores, combined confidence, attribution, label, timestamp) is written to the `content` table and appended to the `audit_log` table.
9. The response — content_id, attribution, confidence, label, and signal detail — is returned to the caller.

The appeal flow is shorter: `POST /appeal` takes a `content_id` and `creator_reasoning`, looks up the existing content record, flips its `status` to `under_review`, and appends a new `audit_log` row of type `appeal` (carrying the original scores plus the appeal reasoning) without touching the original classification. `GET /log` just reads the audit table back out.

## Architecture

```
                         ┌─────────────────────────┐
                         │      POST /submit        │
                         │  {text, creator_id}      │
                         └────────────┬─────────────┘
                                      │
                          Flask-Limiter (10/min, 100/day)
                                      │  (429 if exceeded)
                                      ▼
                    ┌─────────────────────────────────┐
                    │           raw text               │
                    └───────┬───────────────┬──────────┘
                            │               │
                 ┌──────────▼───────┐ ┌─────▼─────────────┐
                 │ Signal 1: LLM     │ │ Signal 2: Stylo    │
                 │ (Groq)            │ │ (pure Python)      │
                 │ -> llm_score      │ │ -> stylo_score      │
                 └──────────┬───────┘ └─────┬─────────────┘
                            │               │
                            └──────┬────────┘
                                   ▼
                     scoring.combine_scores()
                     0.6*llm + 0.4*stylo -> confidence
                                   │
                                   ▼
                     scoring.classify(confidence)
                  likely_ai / uncertain / likely_human
                                   │
                                   ▼
                     labels.generate_label()
                        -> transparency label text
                                   │
                     ┌─────────────┴──────────────┐
                     ▼                             ▼
           storage.insert_content()      storage.insert_audit_entry()
                     │                             │
                     └─────────────┬───────────────┘
                                   ▼
                    JSON response: content_id, attribution,
                    confidence, label, signals, status


                         ┌─────────────────────────┐
                         │      POST /appeal        │
                         │ {content_id, reasoning}  │
                         └────────────┬─────────────┘
                                      ▼
                        storage.get_content(content_id)
                                      │ (404 if missing)
                                      ▼
                   storage.update_content_status("under_review")
                                      │
                                      ▼
                storage.insert_audit_entry(event_type="appeal",
                        appeal_reasoning=..., status="under_review")
                                      │
                                      ▼
                        JSON response: confirmation
```

Submission flow: text arrives, passes rate limiting, is scored by both signals independently, combined into one confidence value, classified into a category, rendered into label text, and every step of that is persisted before the response goes out. Appeal flow: a creator references an existing content_id, the system flips its status and appends an audit entry carrying their reasoning, without altering the original score — the original classification stays in the record as history, and a human reviewer would see both the original decision and the appeal reasoning side by side in `GET /log`.

## Detection Signals

**Signal 1 — LLM-based classification (semantic).** Groq's `llama-3.3-70b-versatile` is given the raw text and a prompt asking it to judge, holistically, whether the writing reads as AI-generated based on stylistic and semantic coherence (evenness of pacing, genericness of phrasing, structural predictability vs. idiosyncrasy and concrete specific detail). It returns `ai_probability` as a float 0–1. This signal captures things pure statistics can't: whether the content of the writing itself feels generic, hedge-y, or implausibly polished. Its blind spot: it can be fooled by AI text that has been manually edited for "voice," and it can be biased against non-native or unusually formal human writers whose phrasing patterns resemble AI defaults.

**Signal 2 — Stylometric heuristics (structural).** Pure Python, no external calls. Combines three measurable properties into one 0–1 score:
- *Sentence-length variance* — human writing swings between short and long sentences; AI text tends toward a narrower band. Low variance nudges the score toward "AI-like."
- *Type-token ratio (vocabulary diversity)*, length-normalized — repetitive, hedge-heavy AI phrasing lowers diversity relative to length.
- *Punctuation density* — heavier connective/list punctuation is common in instruction-tuned model output.

Its blind spot: it is a statistical proxy, not a semantic judgment. Short texts, poetry, and stylistically unusual human writing (deliberately repetitive, minimalist, or punctuation-heavy) can score "AI-like" on structure alone despite being entirely human — this is exactly why it's never used as the sole signal.

**Why these two:** one is semantic (Signal 1), one is purely structural (Signal 2), and they can be computed independently of each other. When they agree, confidence is well-founded from two unrelated angles. When they disagree, that disagreement itself is informative and gets reflected in a lower combined confidence — which is exactly what pushes borderline content into the "uncertain" band instead of a false binary call.

## Uncertainty Representation

`confidence` is a single float in [0, 1] representing "probability this content is AI-generated." It is a weighted combination: `0.6 * llm_score + 0.4 * stylo_score`. The LLM signal is weighted higher because it can access semantic content the heuristics fundamentally cannot; the stylometric signal still meaningfully pulls the result when the two disagree.

A confidence of exactly 0.5 means "no signal either way," not "half AI-generated." Thresholds map confidence to one of three categories:

| Confidence range | Category |
|---|---|
| ≥ 0.75 | `likely_ai` |
| 0.31 – 0.74 | `uncertain` |
| ≤ 0.30 | `likely_human` |

**These thresholds are deliberately asymmetric.** On a creative-sharing platform, a false positive (calling a real human's work AI-generated) does more damage to a creator's credibility than a false negative (missing genuinely AI-generated content) does to platform trust. So the bar to declare "likely AI" (0.75) is set meaningfully higher than the bar to declare "likely human" (0.30), leaving a wider uncertain band biased toward not accusing. A 0.51 score lands solidly in "uncertain" with an uncertain-band label; a 0.95 score clears the AI bar decisively — these two produce visibly different labels, not a binary flip at 0.5.

## Transparency Label Design

Three label variants, each a template with the numeric confidence substituted in:

- **`likely_ai`**: `⚠️ Likely AI-Generated ({pct}% confidence) — Our system's analysis suggests this content was likely generated by an AI tool, based on writing style and structural patterns. If you believe this is incorrect, the creator can appeal this classification.`
- **`likely_human`**: `✅ Likely Human-Written ({pct}% confidence) — Our analysis suggests this content was likely written by a human, based on writing style and structural patterns.`
- **`uncertain`**: `❓ Uncertain Origin ({pct}% confidence) — Our system could not confidently determine whether this content is AI-generated or human-written. The signals we use produced mixed or inconclusive results, so please interpret this content's origin with that uncertainty in mind.`

See README.md for filled-in examples with real confidence numbers.

## Appeals Workflow

Any creator whose content has been classified can appeal by calling `POST /appeal` with `content_id` and `creator_reasoning`. The system:
1. Looks up the existing content record (404 if the ID doesn't exist).
2. Sets `status` to `under_review`.
3. Appends a new `audit_log` entry of type `appeal`, carrying the original attribution/confidence/signal scores plus the creator's reasoning text.
4. Returns a confirmation including the original attribution and confidence, so the creator can see exactly what they're appealing.

A human reviewer opening the appeal queue (in this project, `GET /log` filtered to `event_type == "appeal"`) would see: the content_id, the creator's reasoning, the original attribution and confidence, both individual signal scores that produced it, and the timestamp of the appeal. Automated re-classification is intentionally not implemented — a human is meant to make the final call.

## Anticipated Edge Cases

1. **Short, punchy human writing (e.g., a haiku, a one-line caption, a terse diary entry).** With very few sentences, sentence-length variance is undefined or near-zero by construction — not because the writing is uniform, but because there isn't enough text to vary. This can push the stylometric signal toward "AI-like" purely due to length, not style.
2. **Formal, jargon-heavy human writing (e.g., an academic excerpt, a legal or financial explainer written by a human expert).** High vocabulary diversity, even sentence pacing, and heavier punctuation (semicolons, clause-heavy sentences) are all things our heuristics associate with AI text, but are also completely normal for a human writing in a formal register. This is the borderline case explicitly tested in Milestone 4.

## AI Tool Plan

- **M3 (submission endpoint + first signal):** Provide the "Detection Signals" section above (specifically the Signal 1 description) plus the architecture diagram. Ask for: a Flask app skeleton with a `POST /submit` route stub, and the `llm_signal(text)` function matching the documented return shape (`{"llm_score": float, "reasoning": str, "available": bool}`). Verify by calling `llm_signal()` directly on 2–3 test strings and confirming the score is in [0,1] and the function degrades gracefully with no API key.
- **M4 (second signal + confidence scoring):** Provide the "Detection Signals" (Signal 2) and "Uncertainty Representation" sections plus the diagram. Ask for: `stylometric_signal(text)` implementing the three named sub-metrics, and `combine_scores`/`classify` implementing the documented weights (0.6/0.4) and thresholds (0.75/0.30) exactly. Verify by checking the generated thresholds against the table above line-by-line, and by running the four Milestone 4 test inputs to confirm scores vary meaningfully and roughly match intuition.
- **M5 (production layer):** Provide the "Transparency Label Design" and "Appeals Workflow" sections plus the diagram. Ask for: `generate_label(attribution, confidence)` producing exactly the three template strings above, and the `POST /appeal` endpoint. Verify by calling `generate_label` with confidence values in each of the three bands and diffing the output against the template text verbatim, and by testing the appeal endpoint against a real `content_id` and confirming `GET /log` shows `status: under_review` with `appeal_reasoning` populated.
