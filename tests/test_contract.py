import json
import unittest
from pathlib import Path

from result_contract import build_result, validate_result


class ResultContractTests(unittest.TestCase):
    def setUp(self):
        self.meta = {
            "trace_id": "run-1", "image_sha256": "ab" * 32, "model": "test-model", "profile": "full",
            "elapsed_ms": 0, "cost_usd": None, "error_type": None,
        }
        self.inputs = {
            "sample_id": "页#7", "status": "ok", "notice": "完成", "meta": self.meta,
            "questions": [{"stem": "求\n$x^2$", "options": ["甲", "乙"]}],
        }

    def test_reading_order_and_display_labels(self):
        options = [str(i) for i in range(28)]
        questions = [{"stem": "第一题", "options": []}, {"stem": "第二题", "options": options}]
        row = build_result(**{**self.inputs, "questions": questions, "status": "review"})
        self.assertEqual(row["question_count"], 2)
        self.assertIs(row["is_valid_question"], True)
        first, second = row["questions"]
        self.assertEqual(first, {"question_id": "页#7#1", "order": 1, "stem": "第一题",
                                 "options": [], "option_labels": []})
        self.assertEqual(second["question_id"], "页#7#2")
        self.assertEqual(second["order"], 2)
        self.assertEqual(second["options"], options)
        self.assertEqual(second["option_labels"], list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + ["AA", "AB"])
        self.assertNotIn("order", questions[0])
        validate_result(json.loads(json.dumps(row)))
        row["questions"].reverse()
        with self.assertRaises(ValueError):
            validate_result(row)

    def test_empty_status_and_error_type(self):
        for status, error in (("rejected", None), ("error", "invalid_image")):
            meta = dict(self.meta, error_type=error)
            if error:
                meta["model"] = ""
            row = build_result(**dict(self.inputs, status=status, questions=[], meta=meta))
            self.assertIs(row["is_valid_question"], False)
            self.assertEqual(row["question_count"], 0)
            for bad_status in ("ok", "review", "rejected" if error else "error"):
                with self.subTest(status=bad_status, error=error), self.assertRaises(ValueError):
                    validate_result(dict(row, status=bad_status))

    def test_invalid_builder_inputs(self):
        for questions in (None, {}, [], [1], [{}], [{"stem": "题"}], [{"stem": " ", "options": []}],
                          [{"stem": 1, "options": []}], [{"stem": "题", "options": "AB"}],
                          [{"stem": "题", "options": ["\t"]}], [{"stem": "题", "options": [None]}]):
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                build_result(**dict(self.inputs, questions=questions))
        for status in ("rejected", "error", "unknown"):
            with self.subTest(status=status), self.assertRaises(ValueError):
                build_result(**dict(self.inputs, status=status))

    def test_required_fields_match_schema(self):
        path = Path(__file__).resolve().parents[1] / "schema" / "result.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        row = build_result(**self.inputs)
        for obj, spec in ((row, schema), (row["meta"], schema["properties"]["meta"]),
                          (row["questions"][0], schema["$defs"]["question"])):
            self.assertCountEqual(obj, spec["required"])
            for key in spec["required"]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    value = obj.pop(key)
                    validate_result(row)
                obj[key] = value

    def test_invalid_fields_and_derivations(self):
        row = build_result(**self.inputs)
        for obj, fields in (
            (row, {"id": [" "], "notice": ["", 1], "schema_version": ["2.0"], "question_count": [True, 2],
                   "is_valid_question": [1, False], "status": ["other"]}),
            (row["questions"][0], {"order": [True, 2], "question_id": ["页#7#2"],
                                   "option_labels": [[], ["A"], ["B", "A"]]}),
            (row["meta"], {"image_sha256": ["a", "g" * 64], "model": [None, ""], "trace_id": [" "],
                           "profile": [False], "error_type": ["timeout", ""], "elapsed_ms": [True, -1, 1.5],
                           "cost_usd": [True, -1, "0", float("nan"), float("inf")]}),
        ):
            for key, values in fields.items():
                original = obj[key]
                for value in values:
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        obj[key] = value
                        validate_result(row)
                obj[key] = original
