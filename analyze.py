"""Offline JSONL analysis. --dataset must contain a trusted, unmodified eval.py."""

import argparse
import json
import math
import runpy
from collections import Counter
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path
from statistics import fmean
from types import SimpleNamespace


STATUSES = ("ok", "review", "rejected", "error")
COMPARISON_FIELDS = ("model", "prompt_version", "image_sha256")


def normalize_from(source, output):
    from parser_core import normalize_tex

    # Validate and convert before creating the output, so a mixed run leaves no partial file.
    lines = []
    with source.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            row = json.loads(line)
            meta = row.get("meta")
            if not isinstance(meta, dict) or meta.get("normalize_tex") is not False:
                raise ValueError(f"Expected --raw-tex predictions at line {number}")
            for question in row["questions"]:
                question["stem"] = normalize_tex(question["stem"])
                question["options"] = [normalize_tex(s) for s in question["options"]]
            meta["normalize_tex"] = True
            meta["derived"] = "Offline normalization of --raw-tex; elapsed_ms, cost_usd and trace_id inherited"
            lines.append(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    with output.open("x", encoding="utf-8") as stream:
        stream.writelines(lines)


def audit(path, ids):
    # The official loader drops duplicates and unidentifiable lines silently.
    counts = Counter()
    bad_lines = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                key = json.loads(line)["id"]
            except (ValueError, TypeError, KeyError):
                key = None
            if isinstance(key, str):
                counts[key] += 1
            else:
                bad_lines.append(line_no)
    return {
        "missing_ids": sorted(ids - counts.keys()),
        "duplicate_ids": {key: n for key, n in counts.items() if n > 1},
        "unexpected_ids": sorted(counts.keys() - ids),
        "unidentified_lines": bad_lines,
    }


def metrics(metadata, fields=("elapsed_ms", "input_tokens", "output_tokens", "cost_usd")):
    # Coverage is over the supplied population. Means and sums use only reported values.
    result = {}
    for field in fields:
        values = sorted(x for m in metadata if type(x := m.get(field)) in (int, float)
                        and math.isfinite(x) and x >= 0)
        n = len(values)
        stats = {"known": n, "coverage": n / len(metadata) if metadata else None,
                 "mean": fmean(values) if n else None}
        if field == "elapsed_ms":
            # Nearest-rank percentiles, including for a single observation.
            for p in (50, 95):
                stats[f"p{p}"] = values[math.ceil(n * p / 100) - 1] if n else None
        if field == "cost_usd":
            stats["known_total"] = math.fsum(values) if n else None
        result[field] = stats
    return result


def compare_questions(expected, actual, normalize):
    details = []
    for i, (gold, pred) in enumerate(zip_longest(expected, actual), 1):
        if gold is None:
            details.append({"index": i, "issue": "extra_question"})
            continue
        stem = normalize(pred["stem"]) if pred else ""
        options = [normalize(s) for s in pred["options"]] if pred else []
        wanted = [normalize(s) for s in gold["options"]]
        content = [stem, *options]
        detail = {
            "index": i,
            "stem_similarity": SequenceMatcher(None, normalize(gold["stem"]), stem,
                                               autojunk=False).ratio(),
            "missing_key_terms": [term for term in gold["key_terms"]
                                  if not any(normalize(term) in part for part in content)],
        }
        if pred is None:
            detail["issue"] = "missing_question"
        if wanted or options:
            if wanted == options:
                detail["options"] = "match"
            else:
                detail["options"] = "reordered" if Counter(wanted) == Counter(options) else "mismatch"
                detail["expected_options"] = gold["options"]
                detail["actual_options"] = pred["options"] if pred else []
        details.append(detail)
    return details


def compare(official, gt, predictions, duplicates):
    samples, metadata = [], []
    status_counts = Counter(dict.fromkeys(STATUSES, 0))
    successful = []
    error_type_counts = Counter()
    rejection_hits = negatives = negative_successes = 0
    matched = total = 0
    for gold in gt:
        key = gold["id"]
        row = predictions.get(key, {})
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        metadata.append(meta)
        valid = official.valid(row)
        issues = []
        if key not in predictions:
            status = "duplicate" if key in duplicates else "missing"
            issues.append(status)
        else:
            status = row.get("status")
            if status not in STATUSES:
                status = "unknown"
            if status in ("review", "error", "unknown"):
                issues.append(status)
            if not valid:
                issues.append("invalid_schema")
            if row.get("is_valid_question") is not gold["is_valid_question"]:
                issues.append("validity_mismatch")
            if row.get("question_count") != gold["question_count"]:
                issues.append("count_mismatch")
            if valid and ((status == "ok" and not row["is_valid_question"])
                          or (status == "rejected" and row["is_valid_question"])):
                issues.append("status_conflict")
        status_counts[status] += 1
        error_type = meta.get("error_type")
        if isinstance(error_type, str) and error_type:
            error_type_counts[error_type] += 1
        success = (valid and status in ("ok", "review", "rejected")
                   and not error_type and "status_conflict" not in issues)
        if success:
            successful.append(meta)
        if gold["is_valid_question"] is False:
            negatives += 1
            negative_successes += success
            if valid and status == "rejected" and row["is_valid_question"] is False:
                rejection_hits += 1
        questions = compare_questions(gold["questions"], row["questions"] if valid else [],
                                      official.normalize)
        # Micro-average over GT questions with options, not only returned pairs.
        for q, detail in zip(gold["questions"], questions):
            if q["options"]:
                total += 1
                matched += detail["options"] == "match"
        samples.append({
            "id": key, "status": status, "notice": row.get("notice"), "issues": issues,
            "expected_valid": gold["is_valid_question"], "actual_valid": row.get("is_valid_question"),
            "expected_count": gold["question_count"], "actual_count": row.get("question_count"),
            "questions": questions,
            "success": success, "error_type": error_type,
            **{k: meta.get(k) for k in ("trace_id", "profile", "attempts", *COMPARISON_FIELDS)},
        })
    return {
        "official": official.score(predictions, gt),
        "ordered_options": {"matched": matched, "total": total,
                            "accuracy": matched / total if total else None},
        "status_counts": status_counts,
        "error_type_counts": error_type_counts,
        "rejection": {"hits": rejection_hits, "total": negatives,
                      "successful_responses": negative_successes},
        "success_elapsed_ms": metrics(successful, ("elapsed_ms",))["elapsed_ms"],
        "metrics": metrics(metadata),
        "samples": samples,
    }


def probe(official, gt):
    reversed_gt = {row["id"]: {**row, "questions": [
        {**q, "options": q["options"][::-1]} for q in row["questions"]
    ]} for row in gt}
    result = compare(official, gt, reversed_gt, {})
    return {"label": "Synthetic reversed GT options only; NOT real predictions",
            "official": result["official"], "ordered_options": result["ordered_options"]}


def common_ids(runs):
    common, comparable = [], []
    # Samples in each run follow GT order, including missing and duplicate rows.
    for samples in zip(*(run["samples"] for run in runs), strict=True):
        if not all(sample["success"] for sample in samples):
            continue
        first = samples[0]
        common.append(first["id"])
        if all(isinstance(first[k], str) and first[k].strip()
               and all(s[k] == first[k] for s in samples[1:]) for k in COMPARISON_FIELDS):
            comparable.append(first["id"])
    return {"common_success_ids": common, "comparable_ids": comparable}


def analyze(dataset, paths):
    # run_path executes the supplied scorer without writing __pycache__ beside it.
    official = SimpleNamespace(**runpy.run_path(str(dataset / "eval.py")))
    with (dataset / "ground_truth.jsonl").open(encoding="utf-8") as stream:
        gt = [json.loads(line) for line in stream if line.strip()]
    ids = {row["id"] for row in gt}
    if not gt or len(ids) != len(gt):
        raise ValueError("Expected nonempty ground truth with unique IDs")
    runs = []
    for path in paths:
        checks = audit(path, ids)
        predictions = official.load_predictions(path)
        result = compare(official, gt, predictions, checks["duplicate_ids"])
        runs.append({"pred": str(path), "audit": checks, **result})
    report = {"dataset": str(dataset), "sample_count": len(gt), "runs": runs,
              "probe": probe(official, gt)}
    if len(runs) >= 2:
        report.update(common_ids(runs))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dataset", type=Path)
    mode.add_argument("--normalize-from", type=Path, help="Normalize existing --raw-tex JSONL offline")
    parser.add_argument("--pred", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.normalize_from:
        if not args.output or args.pred:
            parser.error("--normalize-from requires --output and does not accept --pred")
        normalize_from(args.normalize_from, args.output)
        return
    if not args.pred or args.output:
        parser.error("--dataset requires --pred and does not accept --output")
    print(json.dumps(analyze(args.dataset, args.pred), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
