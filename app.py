"""
app.py — Provenance Guard Flask application.

Endpoints:
  POST /submit   — submit content for attribution analysis
  POST /appeal   — contest a classification
  GET  /log      — view recent audit log entries
  GET  /content/<content_id> — look up a single submission's current record
"""

import os
import uuid

from flask import Flask, request, jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv

import storage
import detection
import scoring
import labels

load_dotenv()

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

storage.init_db()


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    data = request.get_json(silent=True) or {}
    text = data.get("text", "").strip()
    creator_id = data.get("creator_id", "").strip()

    if not text:
        return jsonify({"error": "'text' field is required"}), 400
    if not creator_id:
        return jsonify({"error": "'creator_id' field is required"}), 400

    # Signal 1: semantic (LLM)
    llm_result = detection.llm_signal(text)
    # Signal 2: structural (stylometric)
    stylo_result = detection.stylometric_signal(text)

    confidence = scoring.combine_scores(
        llm_result["llm_score"], stylo_result["stylo_score"]
    )
    attribution = scoring.classify(confidence)
    label = labels.generate_label(attribution, confidence)

    content_id = str(uuid.uuid4())
    storage.insert_content(
        content_id=content_id,
        creator_id=creator_id,
        text=text,
        llm_score=llm_result["llm_score"],
        stylo_score=stylo_result["stylo_score"],
        confidence=confidence,
        attribution=attribution,
        label=label,
        status="classified",
    )
    storage.insert_audit_entry(
        content_id=content_id,
        creator_id=creator_id,
        event_type="classification",
        attribution=attribution,
        confidence=confidence,
        llm_score=llm_result["llm_score"],
        stylo_score=stylo_result["stylo_score"],
        status="classified",
    )

    return jsonify({
        "content_id": content_id,
        "attribution": attribution,
        "confidence": confidence,
        "label": label,
        "signals": {
            "llm_score": llm_result["llm_score"],
            "llm_reasoning": llm_result["reasoning"],
            "llm_available": llm_result["available"],
            "stylo_score": stylo_result["stylo_score"],
            "stylo_detail": {
                "sentence_variance": stylo_result["sentence_variance"],
                "type_token_ratio": stylo_result["type_token_ratio"],
                "punct_density": stylo_result["punct_density"],
            },
        },
        "status": "classified",
    }), 200


@app.route("/appeal", methods=["POST"])
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = data.get("content_id", "").strip()
    creator_reasoning = data.get("creator_reasoning", "").strip()

    if not content_id:
        return jsonify({"error": "'content_id' field is required"}), 400
    if not creator_reasoning:
        return jsonify({"error": "'creator_reasoning' field is required"}), 400

    content = storage.get_content(content_id)
    if content is None:
        return jsonify({"error": f"no content found for content_id {content_id}"}), 404

    storage.update_content_status(content_id, "under_review")
    storage.insert_audit_entry(
        content_id=content_id,
        creator_id=content["creator_id"],
        event_type="appeal",
        attribution=content["attribution"],
        confidence=content["confidence"],
        llm_score=content["llm_score"],
        stylo_score=content["stylo_score"],
        status="under_review",
        appeal_reasoning=creator_reasoning,
    )

    return jsonify({
        "content_id": content_id,
        "status": "under_review",
        "message": "Appeal received and logged. This content is now marked "
                    "under review pending human evaluation.",
        "original_attribution": content["attribution"],
        "original_confidence": content["confidence"],
    }), 200


@app.route("/log", methods=["GET"])
def log():
    limit = request.args.get("limit", default=50, type=int)
    entries = storage.get_log(limit=limit)
    return jsonify({"entries": entries}), 200


@app.route("/content/<content_id>", methods=["GET"])
def get_content(content_id):
    content = storage.get_content(content_id)
    if content is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(content), 200


@app.route("/", methods=["GET"])
def index():
    return jsonify({
        "service": "Provenance Guard",
        "endpoints": ["POST /submit", "POST /appeal", "GET /log", "GET /content/<id>"],
    }), 200


if __name__ == "__main__":
    app.run(debug=False, port=5000)
