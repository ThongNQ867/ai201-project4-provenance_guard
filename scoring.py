"""
scoring.py — Combines the two independent signals into a single
calibrated confidence score, and maps that score to an attribution
category.

Design decision (see planning.md "Uncertainty representation"):
  confidence = probability the content is AI-generated, in [0, 1].
  0.5 means "no signal", not "half AI". Distance from 0.5 is what
  communicates certainty to the label layer.

Weighting: LLM signal is weighted higher (0.6) than the stylometric
signal (0.4) because it captures semantic coherence the heuristics
cannot see at all (heuristics are purely structural). The stylometric
signal still meaningfully pulls the score when the two disagree.

Thresholds are DELIBERATELY ASYMMETRIC. A false positive (calling a
human's work AI-generated) is worse than a false negative on a creative
platform — it damages a real creator's credibility. So the bar to call
something "likely AI" is set higher (0.75) than the bar to call
something "likely human" is set low (0.30), leaving a wider uncertain
band on the AI-accusation side.
"""

AI_THRESHOLD = 0.75      # confidence >= this -> "likely_ai"
HUMAN_THRESHOLD = 0.30   # confidence <= this -> "likely_human"

LLM_WEIGHT = 0.6
STYLO_WEIGHT = 0.4


def combine_scores(llm_score: float, stylo_score: float) -> float:
    combined = (LLM_WEIGHT * llm_score) + (STYLO_WEIGHT * stylo_score)
    return round(max(0.0, min(1.0, combined)), 4)


def classify(confidence: float) -> str:
    """Maps a combined confidence score to one of three attribution categories."""
    if confidence >= AI_THRESHOLD:
        return "likely_ai"
    if confidence <= HUMAN_THRESHOLD:
        return "likely_human"
    return "uncertain"
