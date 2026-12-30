import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import cpu_ocr
from result_contract import validate_result


def page(*fragments):
    return {"rec_boxes": [[x, y, x + 120, y + 20] for x, y, _ in fragments],
            "rec_texts": [text for _, _, text in fragments]}


class CpuOCRTests(unittest.TestCase):
    def test_columns_and_staggered_options(self):
        result = cpu_ocr.questions(page(
            (540, 10, "3、求长度。"), (180, 50, "B. 乙"), (20, 20, "1. 请选择："),
            (20, 54, "A. 甲"), (20, 90, "2. 计算"), (20, 120, "2.5 + 3")), 900)
        self.assertEqual(result, [
            {"stem": "1. 请选择：", "options": ["甲", "乙"]},
            {"stem": "2. 计算\n2.5 + 3", "options": []},
            {"stem": "3、求长度。", "options": []},
        ])

    def test_non_question_and_uncertain_options(self):
        self.assertEqual(cpu_ocr.questions(page(), 800), [])
        self.assertEqual(cpu_ocr.questions(page((20, 10, "图书馆开放时间")), 800), [])
        text = "哪项正确？ A. x C. y"
        self.assertEqual(cpu_ocr.questions(page((20, 10, text)), 800), [{"stem": text, "options": []}])

    def test_offline_batch_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            det = root / "PP-OCRv6_small_det_infer"
            rec = root / "PP-OCRv6_small_rec_infer"
            det.mkdir()
            rec.mkdir()
            for name in ("a", "b", "c", "d"):
                Image.new("RGB", (600, 80)).save(root / f"{name}.png")
            (root / "broken.png").write_bytes(b"bad image")
            paddle = Mock()
            engine = paddle.PaddleOCR.return_value
            engine.predict.side_effect = [RuntimeError("sensitive"), [page() | {"rec_texts": ["bad box"]}],
                                          [page()], [page((20, 10, "选哪种？（A）飞机（B）火车"))]]
            out = root / "result.jsonl"
            stderr = io.StringIO()
            with patch.dict(os.environ, VLM_LOG_DIR=tmp), patch.dict(sys.modules, paddleocr=paddle), \
                    redirect_stderr(stderr):
                code = cpu_ocr.main(["--images", tmp, "--output", str(out), "--models", tmp])
                self.assertEqual(os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"], "True")
            paddle.PaddleOCR.assert_called_once_with(
                device="cpu", text_detection_model_name="PP-OCRv6_small_det",
                text_recognition_model_name="PP-OCRv6_small_rec", use_doc_orientation_classify=False,
                use_doc_unwarping=False, use_textline_orientation=False, enable_mkldnn=False,
                cpu_threads=4, text_detection_model_dir=str(det), text_recognition_model_dir=str(rec))
            self.assertEqual(engine.predict.call_count, 4)
            self.assertEqual(code, 1)
            summary = json.loads(stderr.getvalue())
            self.assertEqual(summary["failures"], 3)
            self.assertGreaterEqual(summary["wall_ms"], summary["startup_ms"])
            rows = list(map(json.loads, out.read_text().splitlines()))
            self.assertEqual([r["status"] for r in rows], ["error", "error", "error", "rejected", "review"])
            self.assertEqual([r["meta"]["error_type"] for r in rows[:3]],
                             ["ocr_error", "rule_error", "invalid_image"])
            self.assertEqual(rows[-1]["questions"][0]["options"], ["飞机", "火车"])
            logs = (root / "attempts.jsonl").read_text()
            self.assertNotIn("sensitive", logs)
            self.assertNotIn("飞机", json.dumps(list(map(json.loads, logs.splitlines())), ensure_ascii=False))
            self.assertEqual(len({r["meta"]["trace_id"] for r in rows}), 5)
            for row, log in zip(rows, map(json.loads, logs.splitlines()), strict=True):
                validate_result(row)
                self.assertTrue(log["timestamp_utc"])
                self.assertEqual(log["trace_id"], row["meta"]["trace_id"])
                self.assertIsNone(log["cost_usd"])
                self.assertEqual(log["elapsed_ms"], log["predict_ms"] + log["rules_ms"])
                data = (root / f"{row['id']}.png").read_bytes()
                self.assertEqual(log["image_sha256"], hashlib.sha256(data).hexdigest())
