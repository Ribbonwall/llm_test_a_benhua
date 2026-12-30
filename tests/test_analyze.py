import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import analyze


# A tiny dataset-local scorer with a distinctive score: the CLI must use it as-is.
SCORER = '''
import json
from collections import Counter


def normalize(s):
    return s.replace("$", "").replace(" ", "").lower()


def load_predictions(path):
    rows = []
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row.get("id"), str):
            rows.append(row)
    counts = Counter(r["id"] for r in rows)
    return {r["id"]: r for r in rows if counts[r["id"]] == 1}


def valid(row):
    return row.get("question_count") == len(row.get("questions", []))


def score(predictions, gt):
    return {"fixture_score": sum(valid(predictions.get(g["id"], {})) for g in gt) / len(gt)}
'''


def row(key, *questions, status="ok", **meta):
    return {"id": key, "is_valid_question": bool(questions), "question_count": len(questions),
            "questions": questions, "status": status, "meta": meta}


Q = {"stem": "x", "options": ["A", "B"], "key_terms": ["x", "B"]}


class TestAnalyze(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "eval.py").write_text(SCORER)
        self.gt = self.write("ground_truth.jsonl", row("1", Q, Q), row("2", Q), row("3"))

    def write(self, name, *rows):
        path = self.root / name
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return path

    def test_cli_multiple_runs_and_in_memory_probe(self):
        a = self.write("a", row("1", {"stem": "$ X $", "options": [" a ", "$b$"]},
                                {"stem": "x", "options": ["B", "A"]}, trace_id="t"),
                       row("2", {"stem": "y", "options": ["A", "A"]}, status="review"),
                       row("3", status="rejected"))
        b = self.write("b")
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        output = subprocess.check_output([sys.executable, analyze.__file__, "--dataset", self.root,
                                          "--pred", a, b])
        report = json.loads(output)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})
        first, second = report["runs"]
        self.assertEqual(first["official"], {"fixture_score": 1})
        self.assertEqual(second["official"], {"fixture_score": 0})
        self.assertEqual(first["ordered_options"], {"matched": 1, "total": 3, "accuracy": 1/3})
        first_sample, second_sample, _ = first["samples"]
        self.assertEqual(first_sample["trace_id"], "t")
        self.assertEqual(first_sample["questions"][0]["stem_similarity"], 1)
        self.assertEqual(first_sample["questions"][1]["options"], "reordered")
        q = second_sample["questions"][0]
        self.assertEqual(q["options"], "mismatch")
        self.assertEqual(q["missing_key_terms"], ["x", "B"])
        self.assertEqual(q["stem_similarity"], 0)
        self.assertIn("NOT real", report["probe"]["label"])
        self.assertEqual(report["probe"]["official"], first["official"])
        self.assertEqual(report["probe"]["ordered_options"]["accuracy"], 0)

    def test_missing_duplicate_unidentified_and_invalid_do_not_shrink_denominator(self):
        path = self.write("bad", row("1", Q, Q, cost_usd=1), row("1", Q, Q),
                          row("2", Q) | {"question_count": 2}, row("other"), {"id": 5})
        with path.open("a") as stream:
            stream.write("{\n")
        run = analyze.analyze(self.root, [path])["runs"][0]
        self.assertEqual(run["audit"], {"missing_ids": ["3"], "duplicate_ids": {"1": 2},
                                         "unexpected_ids": ["other"], "unidentified_lines": [5, 6]})
        self.assertEqual(run["official"]["fixture_score"], 0)
        self.assertEqual(run["ordered_options"], {"matched": 0, "total": 3, "accuracy": 0})
        self.assertEqual([s["status"] for s in run["samples"]], ["duplicate", "ok", "missing"])
        self.assertIn("invalid_schema", run["samples"][1]["issues"])
        self.assertIsNone(run["metrics"]["cost_usd"]["known_total"])
        self.assertIsNone(run["metrics"]["elapsed_ms"]["p95"])

    def test_rejection_and_latency_exclude_service_failures_without_changing_score(self):
        self.write("ground_truth.jsonl", *(row(str(i)) for i in range(1, 8)))
        path = self.write("pred", row("1", status="rejected", elapsed_ms=5),
                          row("2", Q, status="review", elapsed_ms=15),
                          row("3", status="error", error_type="network_error", elapsed_ms=500),
                          row("4", Q, error_type="network_error", elapsed_ms=400),
                          row("5", status="rejected") | {"question_count": 1},
                          row("6", Q, status="rejected", elapsed_ms=100))
        report = analyze.analyze(self.root, [path])
        self.assertNotIn("common_success_ids", report)
        run = report["runs"][0]
        self.assertEqual(run["official"], {"fixture_score": 5/7})
        self.assertEqual(run["error_type_counts"], {"network_error": 2})
        self.assertEqual(run["rejection"], {"hits": 1, "total": 7, "successful_responses": 2})
        self.assertEqual(run["success_elapsed_ms"], {"known": 2, "coverage": 1, "mean": 10,
                                                     "p50": 5, "p95": 15})
        self.assertEqual(run["metrics"]["elapsed_ms"]["p95"], 500)

    def test_common_success_and_comparable_ids_across_all_runs(self):
        meta = dict(model="m", prompt_version="v", image_sha256="hash")
        rows = [row("1", Q, **meta), row("2", Q, status="review", **meta),
                row("3", status="rejected", **meta)]
        a = self.write("a", *rows)
        b = self.write("b", *reversed(rows))
        report = analyze.analyze(self.root, [a, b])
        self.assertEqual(report["common_success_ids"], ["1", "2", "3"])
        self.assertEqual(report["comparable_ids"], ["1", "2", "3"])
        for field in meta:
            with self.subTest(field=field):
                c = self.write("c", row("1", Q, **(meta | {field: "other"})),
                               row("2", Q, **(meta | {field: " "})),
                               row("3", status="error", **meta))
                report = analyze.analyze(self.root, [a, b, c])
                self.assertEqual(report["common_success_ids"], ["1", "2"])
                self.assertEqual(report["comparable_ids"], [])
        bad = self.write("bad", row("1", Q, error_type="invalid_response"),
                         row("2", Q) | {"question_count": 0}, row("3", status="unknown"))
        report = analyze.analyze(self.root, [a, bad])
        self.assertEqual(report["common_success_ids"], [])
        self.assertIsNone(report["runs"][1]["success_elapsed_ms"]["mean"])

    def test_normalize_from_cli_inherits_metadata_without_overwriting(self):
        meta = dict(normalize_tex=False, elapsed_ms=20, cost_usd=0.1, trace_id="t")
        q = {"stem": "求 $x^2$", "options": ["$a_1$", "B"]}
        raw = self.write("raw", row("1", q, q, status="review", **meta),
                         row("2", status="error", error_type="network_error", **meta))
        before = raw.read_bytes()
        output = self.root / "new"
        subprocess.check_call([sys.executable, analyze.__file__, "--normalize-from", raw,
                               "--output", output])
        first, second = map(json.loads, output.read_text().splitlines())
        self.assertEqual(first["questions"], [{"stem": "求 $x^{2}$", "options": ["$a_{1}$", "B"]}] * 2)
        self.assertEqual(first["status"], "review")
        self.assertEqual(second["questions"], [])
        self.assertEqual(second["meta"]["error_type"], "network_error")
        for item in (first, second):
            self.assertIs(item["meta"]["normalize_tex"], True)
            for key in ("elapsed_ms", "cost_usd", "trace_id"):
                self.assertEqual(item["meta"][key], meta[key])
                self.assertIn(key, item["meta"]["derived"])
        for target in (raw, output):
            with self.assertRaises(FileExistsError):
                analyze.normalize_from(raw, target)
        self.assertEqual(raw.read_bytes(), before)

    def test_normalize_from_rejects_mixed_run_without_partial_output(self):
        raw = self.write("mixed", row("1", Q, normalize_tex=False), row("2", Q, normalize_tex=True))
        output = self.root / "new"
        with self.assertRaisesRegex(ValueError, "--raw-tex"):
            analyze.normalize_from(raw, output)
        self.assertFalse(output.exists())

    def test_status_and_coverage(self):
        path = self.write("stats", row("1", Q, elapsed_ms=30, input_tokens=100, cost_usd=0.3),
                          row("2", status="error", elapsed_ms=20, cost_usd=None, attempts=2),
                          row("3", status="rejected", elapsed_ms=10, input_tokens=50,
                              output_tokens=0, cost_usd=0))
        run = analyze.analyze(self.root, [path])["runs"][0]
        self.assertEqual(run["status_counts"], {"ok": 1, "review": 0, "error": 1, "rejected": 1})
        self.assertIn("count_mismatch", run["samples"][0]["issues"])
        self.assertEqual(run["samples"][1]["attempts"], 2)
        self.assertIn("error", run["samples"][1]["issues"])
        self.assertEqual(run["samples"][2]["issues"], [])
        stats = run["metrics"]
        self.assertEqual(stats["elapsed_ms"], {"known": 3, "coverage": 1, "mean": 20,
                                               "p50": 20, "p95": 30})
        self.assertEqual(stats["input_tokens"]["mean"], 75)
        self.assertEqual(stats["output_tokens"]["mean"], 0)
        self.assertEqual(stats["cost_usd"], {"known": 2, "coverage": 2/3, "mean": 0.15,
                                             "known_total": 0.3})


if __name__ == "__main__":
    unittest.main()
