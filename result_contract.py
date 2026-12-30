"""Shared v1 output contract for single-image transcription engines."""

import math
import re

SCHEMA_VERSION = "1.0"


def _text(value, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-blank string")


def _option_labels(options: list[str]) -> list[str]:
    labels = []
    for number in range(1, len(options) + 1):
        label = ""
        while number:
            number, digit = divmod(number - 1, 26)
            label = chr(ord("A") + digit) + label
        labels.append(label)
    return labels


def _validate_questions(questions: list[dict]) -> None:
    if not isinstance(questions, list):
        raise ValueError("questions must be an array")
    for question in questions:
        if not isinstance(question, dict) or not isinstance(question.get("options"), list):
            raise ValueError("each question must have an options array")
        _text(question.get("stem"), "stem")
        for option in question["options"]:
            _text(option, "option")


def _validate_meta(meta: dict, status: str) -> None:
    if not isinstance(meta, dict) or "cost_usd" not in meta or "error_type" not in meta:
        raise ValueError("meta must include cost_usd and error_type")
    for field in ("trace_id", "image_sha256", "profile"):
        _text(meta.get(field), f"meta.{field}")
    if not re.fullmatch(r"[0-9a-f]{64}", meta["image_sha256"]):
        raise ValueError("invalid meta.image_sha256")
    # Image decoding or configuration can fail before a model is configured.
    if status != "error" or meta.get("model") != "":
        _text(meta.get("model"), "meta.model")
    if status == "error":
        _text(meta["error_type"], "meta.error_type")
    elif meta["error_type"] is not None:
        raise ValueError("meta.error_type must be null unless status is error")
    if type(meta.get("elapsed_ms")) is not int or meta["elapsed_ms"] < 0:
        raise ValueError("invalid meta.elapsed_ms")
    cost = meta["cost_usd"]
    if cost is not None and (type(cost) not in (int, float) or cost < 0
                             or (isinstance(cost, float) and not math.isfinite(cost))):
        raise ValueError("invalid meta.cost_usd")


def validate_result(row: dict) -> None:
    """Raise ValueError for invalid v1 fields, including cross-field inconsistencies."""
    if not isinstance(row, dict) or row.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("expected a v1 result")
    _text(row.get("id"), "id")
    _text(row.get("notice"), "notice")
    questions = row.get("questions")
    _validate_questions(questions)
    if type(row.get("question_count")) is not int or row["question_count"] != len(questions):
        raise ValueError("invalid question_count")
    if row.get("is_valid_question") is not bool(questions):
        raise ValueError("invalid is_valid_question")
    status = row.get("status")
    if status not in (("ok", "review") if questions else ("rejected", "error")):
        raise ValueError("status inconsistent with questions")
    _validate_meta(row.get("meta"), status)
    for order, question in enumerate(questions, 1):
        if type(question.get("order")) is not int or question["order"] != order:
            raise ValueError("invalid question order")
        if question.get("question_id") != f"{row['id']}#{order}":
            raise ValueError("invalid question_id")
        if question.get("option_labels") != _option_labels(question["options"]):
            raise ValueError("invalid option_labels")


def build_result(*, sample_id: str, status: str, notice: str, questions: list[dict], meta: dict) -> dict:
    """Attach derived fields to cleaned engine output without changing its text."""
    _validate_questions(questions)
    items = []
    for order, question in enumerate(questions, 1):
        options = question["options"]
        items.append({
            "stem": question["stem"], "options": options.copy(),
            "question_id": f"{sample_id}#{order}", "order": order,
            "option_labels": _option_labels(options),
        })
    row = {
        "schema_version": SCHEMA_VERSION, "id": sample_id, "status": status, "notice": notice,
        "is_valid_question": bool(items), "question_count": len(items), "questions": items, "meta": meta,
    }
    validate_result(row)
    return row
