import base64
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from PIL import Image

import infer
import parser_core as core
from result_contract import validate_result


def picture(fmt="PNG", size=(24, 12)):
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, format=fmt)
    return buf.getvalue()


def event(kind, **fields):
    data = json.dumps({"type": kind, **fields}, ensure_ascii=False)
    return f"event: {kind}\r\ndata: {data}\r\n\r\n".encode()


def response(questions, review=False, usage=True):
    text = json.dumps({"questions": questions, "needs_review": review}, ensure_ascii=False)
    completed = {"status": "completed"}
    if usage:
        completed["usage"] = {"input_tokens": 100, "output_tokens": 30}
    return io.BytesIO(
        b": ping\n\n" + event("response.created")
        + event("response.output_text.delta", delta=text[:5])
        + event("response.output_text.delta", delta=text[5:])
        + event("response.completed", response=completed)
        + b"data: [DONE]\n\n"
    )


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {
            "VLM_BASE_URL": "https://example.invalid/v1/", "VLM_API_KEY": "fake-private-key",
            "VLM_MODEL": "fake-model", "VLM_LOG_DIR": str(self.root / "logs"),
            "VLM_INPUT_USD_PER_M": "2", "VLM_OUTPUT_USD_PER_M": "5",
        }
        self.enterContext(patch.object(os, "environ", self.env))
        self.send = self.enterContext(patch.object(core, "build_opener")).return_value.open
        self.image = picture()

    def logs(self):
        return [json.loads(line) for line in core.log_path().read_text().splitlines()]

    def test_request_and_profiles(self):
        self.send.side_effect = [response([]), response([])]
        payloads = []
        for profile, size in (("full", (2048, 1024)), ("small", (768, 384))):
            row = core.parse_image(picture("JPEG", (2400, 1200)), "a", profile)
            self.assertEqual(row["status"], "rejected")
            self.assertFalse(row["is_valid_question"])
            self.assertEqual(row["question_count"], 0)
            request = self.send.call_args.args[0]
            self.assertEqual(request.full_url, "https://example.invalid/v1/responses")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer fake-private-key")
            body = json.loads(request.data)
            self.assertIs(body["stream"], True)
            self.assertIs(body["store"], False)
            self.assertEqual(body["reasoning"], {"effort": "high"})
            self.assertEqual(body["model"], "fake-model")
            self.assertTrue(body["instructions"])
            user, = body["input"]
            self.assertEqual(user["role"], "user")
            text, image = user["content"]
            self.assertEqual(text["type"], "input_text")
            self.assertEqual(image["type"], "input_image")
            prefix, data = image.pop("image_url").split(",")
            self.assertEqual(prefix, "data:image/png;base64")
            with Image.open(io.BytesIO(base64.b64decode(data))) as png:
                self.assertEqual(png.format, "PNG")
                self.assertEqual(png.size, size)
            payloads.append(body)
        self.assertEqual(*payloads)

    def test_request_defaults_and_custom_text(self):
        default = json.loads(core._request("model", self.image).data)
        self.assertEqual(default["instructions"], core.INSTRUCTIONS)
        self.assertEqual(default["input"][0]["content"][0]["text"], core.INPUT_TEXT)
        self.assertEqual(default["reasoning"], {"effort": "high"})
        custom = json.loads(core._request("model", self.image, effort="medium",
                                          instructions="指令", input_text="输入").data)
        self.assertEqual(custom["instructions"], "指令")
        self.assertEqual(custom["input"][0]["content"][0]["text"], "输入")
        self.assertEqual(custom["reasoning"], {"effort": "medium"})
        with self.assertRaises(ValueError):
            core._request("model", self.image, effort="auto")
        for args in ({"model_override": " "}, {"effort": "auto"}):
            with self.assertRaises(ValueError):
                core.parse_image(self.image, "a", **args)
        self.send.assert_not_called()

    def test_model_specific_efforts_and_maximum_by_default(self):
        standard = ("low", "medium", "high")
        extended = standard + ("xhigh", "max", "ultra")
        for model, choices in (("gpt-6.3-astra", extended), ("gpt-6.2-sol", extended),
                               ("glm-5.3-flash", standard), ("gpt-6.3-astra-preview", standard),
                               ("GPT-6.2-SOL", standard), ("unknown", standard)):
            with self.subTest(model=model):
                self.assertEqual(core.efforts_for(model), choices)
                body = json.loads(core._request(model, self.image).data)
                self.assertEqual(body["reasoning"], {"effort": choices[-1]})
                for effort in choices:
                    body = json.loads(core._request(model, self.image, effort=effort).data)
                    self.assertEqual(body["reasoning"], {"effort": effort})
                self.send.return_value = response([])
                row = core.parse_image(self.image, "a", model_override=model)
                body = json.loads(self.send.call_args.args[0].data)
                self.assertEqual(body["reasoning"], {"effort": choices[-1]})
                for record in (row["meta"], self.logs()[-1]):
                    self.assertEqual(record["effort"], choices[-1])

    def test_unsupported_effort_rejected_for_override_without_fallback(self):
        self.env["VLM_MODEL"] = "gpt-6.3-astra"
        for effort in ("", "xhigh", "max", "ultra"):
            with self.assertRaises(ValueError):
                core._request("glm-5.3-flash", self.image, effort=effort)
            with self.assertRaises(ValueError):
                core.parse_image(self.image, "a", model_override="glm-5.3-flash", effort=effort)
        self.send.assert_not_called()

    def test_figure_prompt_model_override_and_raw_tex(self):
        figures = [{"bbox": [0, 350, 450, 600], "caption": "几何图"},
                   {"bbox": [500.5, 650, 1000, 1000], "caption": "电路图"}]
        questions = [{"stem": "无图", "options": [], "bbox": [10, 0, 900, 235.5], "figures": []},
                     {"stem": "$x^2$", "options": ["A. 甲", "B. 乙"], "bbox": [0, 250, 1000, 1000],
                      "figures": figures}]
        self.send.return_value = response(questions)
        before = self.env.copy()
        row = core.parse_image(self.image, "a", raw_tex=True, model_override="second-model",
                               effort="high", with_figures=True)
        self.assertEqual(self.env, before)
        validate_result(row)
        self.assertEqual(row["status"], "ok")
        first, second = row["questions"]
        self.assertEqual(first["bbox"], questions[0]["bbox"])
        self.assertEqual(second["bbox"], questions[1]["bbox"])
        self.assertEqual(first["figures"], [])
        self.assertEqual(second["figures"], figures)
        self.assertEqual(second["stem"], "$x^2$")
        self.assertEqual(second["options"], ["甲", "乙"])
        self.assertEqual(second["display"], dict(stem_md="$x^2$", options_md=["甲", "乙"], source="fallback"))
        body = json.loads(self.send.call_args.args[0].data)
        self.assertEqual(body["model"], "second-model")
        self.assertEqual(body["reasoning"], {"effort": "high"})
        self.assertEqual(body["input"][0]["content"][0]["text"], core.FIGURES_INPUT_TEXT)
        for word in ("figures", "bbox", "caption", "整页", "1000", "矢量", "大小写", "单位", "表格", "电路图",
                     "整题", "左右", "上下", "题组", "小问", "一题多图", "null", "[x1,y1,x2,y2]"):
            self.assertIn(word, body["instructions"])
        log, = self.logs()
        self.assertNotIn("几何图", str(log))
        for record in (row["meta"], log):
            self.assertEqual(record["model"], "second-model")
            self.assertEqual(record["prompt_version"], "transcribe-layout-v5")
            self.assertEqual(record["effort"], "high")
            self.assertEqual(record["input_tokens"], 100)
            for field in ("input_usd_per_m", "output_usd_per_m", "cost_usd"):
                self.assertIsNone(record[field])

    def test_web_prompts_merge_print_wraps_and_preserve_structure(self):
        docs = (Path(__file__).resolve().parents[1] / "PROMPTS.md").read_text(encoding="utf-8")
        for prompt in (core.FIGURES_INSTRUCTIONS, core.CROP_INSTRUCTIONS):
            self.assertIn(f"```text\n{prompt}\n```", docs)
            for rule in ("小朋友", "英文单词之间保留必要空格", "各小问、独立公式", "配图标记独立成行", "下划线数量"):
                self.assertIn(rule, prompt)
            self.assertNotIn("保留换行和", prompt)

    def test_layout_places_figures_in_stem_and_options_without_rewriting_tex(self):
        figures = [dict(bbox=[i, 10, i + 60, 80], caption="图") for i in range(0, 600, 100)]
        stem = "{{fig:2}}题干\n" + r"$\frac{{x_1}}{{y^2}}${{fig:1}}{{fig:3}}后文{{fig:6}}"
        options = [r"$\sqrt{x_1}${{fig:4}}项", "{{fig:5}}"]
        self.send.return_value = response([dict(stem=stem, options=["A. " + options[0], "B. " + options[1]],
                                                figures=figures, bbox=[0, 0, 1000, 1000])])
        row = core.parse_image(self.image, "a", with_figures=True)
        validate_result(row)
        self.assertEqual(row["status"], "ok")
        self.assertFalse(row["meta"]["normalize_tex"])
        q, = row["questions"]
        self.assertEqual(q["figures"], figures)
        self.assertEqual(q["stem"], "题干\n" + r"$\frac{{x_1}}{{y^2}}$后文")
        self.assertEqual(q["options"], [r"$\sqrt{x_1}$项", "B"])
        self.assertEqual(q["display"], dict(stem_md=stem, options_md=[options[0], "B" + options[1]], source="vlm"))
        self.assertIn("{{fig:1}}{{fig:2}}", json.loads(self.send.call_args.args[0].data)["instructions"])

    def test_layout_bad_markers_never_reassign_a_surviving_crop(self):
        figure = dict(bbox=[10, 20, 80, 90], caption="图")
        for refs, figs in [(["", ""], [figure]), (["1", "1"], [figure]), (["2", ""], [figure]),
                           (["1", ""], [{}, figure]), (["1", "2"], [{}, figure]), (["1", ""], []),
                           (["0", ""], [figure]), (["-2", ""], [figure]), (["N", ""], [figure])]:
            with self.subTest(refs=refs, figures=figs):
                first, second = ["{{fig:%s}}" % ref if ref else "" for ref in refs]
                self.send.return_value = response([dict(stem="求" + first + "$x_1$", options=["甲" + second],
                                                        figures=figs, bbox=[0, 0, 1000, 1000])])
                row = core.parse_image(self.image, "a", with_figures=True)
                self.assertEqual(row["status"], "review" if {} in figs else "ok")
                q, = row["questions"]
                self.assertEqual(q["figures"], [figure] if figs else [])
                self.assertEqual((q["stem"], q["options"]), ("求$x_1$", ["甲"]))
                self.assertEqual(q["display"], dict(stem_md="求$x_1$", options_md=["甲"], source="fallback"))

    def test_crop_broken_or_duplicate_indices_preserve_text_not_positions(self):
        boxes = [dict(index=1, bbox=[1, 2, 10, 20]), dict(index=2, bbox=[20, 2, 30, 20])]
        for refs in ("{{fig:1}}{{fig:1}}", "{{fig:1}}{{fig:2}", "{{fig:01}}{{fig:2}}"):
            self.send.return_value = response([dict(stem="题" + refs + r"$x^2$" + "\n答案：___", options=[])])
            row = core.parse_image(self.image, "a", crop_figures=boxes)
            self.assertEqual(row["status"], "ok")
            q, = row["questions"]
            self.assertEqual(q["stem"], "题$x^2$\n答案：___")
            self.assertEqual(q["display"], dict(stem_md=q["stem"], options_md=[], source="fallback"))

    def test_crop_prompt_only_sends_local_boxes_and_rejects_unsafe_inputs(self):
        box = [10, 20.5, 100, 300]
        self.send.return_value = response([dict(stem="求$x^2$", options=["甲{{fig:1}}", "乙"])])
        row = core.parse_image(self.image, "a", crop_figures=[dict(index=1, bbox=box, caption="private OCR")])
        q, = row["questions"]
        self.assertEqual(q["display"], dict(stem_md="求$x^2$", options_md=["甲{{fig:1}}", "乙"], source="vlm"))
        self.assertEqual(q["options"], ["甲", "乙"])
        self.assertNotIn("figures", q)
        self.assertNotIn("bbox", q)
        self.assertEqual(row["meta"]["prompt_version"], "transcribe-crop-v2")
        body = json.loads(self.send.call_args.args[0].data)
        self.assertEqual(body["instructions"], core.CROP_INSTRUCTIONS)
        for word in ("Paddle", "切片", "甲乙", "数值", "公式", "{{fig:N}}"):
            self.assertIn(word, body["instructions"])
        text = body["input"][0]["content"][0]["text"]
        self.assertEqual(json.loads(text.removeprefix(core.CROP_INPUT_TEXT)), [dict(index=1, bbox=box)])
        for args in (dict(with_figures=True, crop_figures=[]), dict(crop_figures=[dict(index=2, bbox=box)]),
                     dict(crop_figures=[dict(index=1, bbox=[0, 0, 1001, 30])])):
            with self.assertRaises(ValueError):
                core.parse_image(self.image, "a", **args)
        self.send.assert_called_once()

    def test_crop_rejects_external_images_and_solution_sections(self):
        for extra in ("![图](https://example.invalid/)", "data:image/png;base64,AA==", "\n答案：A", "\n【解析】计算"):
            self.send.return_value = response([dict(stem="题" + extra, options=[])])
            row = core.parse_image(self.image, "a", crop_figures=[])
            self.assertEqual(row["meta"]["error_type"], "invalid_response")
            self.assertEqual(row["questions"], [])

    def test_display_rejects_decorated_solutions_and_unrecognized_references(self):
        for text in ("**求值**{{fig:1}}\n**答案：A**", "题\n__答案：A__", "题\n> **解析**：计算",
                     "题\n__答案：__ A", "题\n> __参考答案：__B", "题{{fig:1x", "题{{fig:12x 后文",
                     "**求值**", "题{{fig=1}}", "题{{figure:1}}"):
            with self.subTest(text=text):
                self.send.return_value = response([dict(stem=text, options=[])])
                row = core.parse_image(self.image, "a", crop_figures=[])
                self.assertEqual(row["meta"]["error_type"], "invalid_response")
                self.assertEqual(row["questions"], [])

    def test_display_keeps_math_multiplication_and_blanks(self):
        stem = "求 $x_{{fig_1}}^2 + a**b**c$，2*3*4=____\n答案：___\n答案：__ 人"
        self.send.return_value = response([dict(stem=stem, options=[])])
        row = core.parse_image(self.image, "a", crop_figures=[])
        self.assertEqual(row["status"], "ok")
        q, = row["questions"]
        self.assertEqual(q["stem"], stem)
        self.assertEqual(q["display"]["stem_md"], stem)

    def test_crop_only_lost_diagram_options_require_review(self):
        boxes = [dict(index=1, bbox=[1, 2, 10, 20]), dict(index=2, bbox=[20, 2, 30, 20])]
        refs = ["{{fig:1}}", "{{fig:2}}"]
        labeled = ["A" + refs[0], "B" + refs[1]]
        for options, crops, status, source in ((refs, [], "review", "fallback"),
                                               (labeled, [], "review", "fallback"),
                                               (refs[:1] * 2, boxes, "review", "fallback"),
                                               (refs, boxes, "ok", "vlm"),
                                               (["A", "B"], boxes, "ok", "fallback")):
            with self.subTest(options=options, crops=crops):
                self.send.return_value = response([dict(stem="选图", options=options)])
                row = core.parse_image(self.image, "a", crop_figures=crops)
                validate_result(row)
                self.assertEqual(row["status"], status)
                q, = row["questions"]
                self.assertEqual(q["options"], ["A", "B"])
                self.assertEqual(q["display"], dict(stem_md="选图", source=source,
                                                    options_md=labeled if source == "vlm" else q["options"]))

    def test_same_model_override_retains_rates_and_legacy_prompt(self):
        self.send.return_value = response([{"stem": "题", "options": []}])
        row = core.parse_image(self.image, "a", model_override="fake-model", effort="medium")
        self.assertNotIn("display", row["questions"][0])
        self.assertNotIn("figures", row["questions"][0])
        self.assertNotIn("bbox", row["questions"][0])
        body = json.loads(self.send.call_args.args[0].data)
        self.assertEqual(body["instructions"], core.INSTRUCTIONS)
        self.assertEqual(body["reasoning"], {"effort": "medium"})
        for record in (row["meta"], *self.logs()):
            self.assertEqual(record["prompt_version"], "transcribe-v1")
            self.assertEqual(record["effort"], "medium")
            self.assertEqual((record["input_usd_per_m"], record["output_usd_per_m"]), (2, 5))
            self.assertAlmostEqual(record["cost_usd"], 0.00035)

    def test_layout_multiple_questions_without_figures(self):
        boxes = [[5, 5, 500, 410], [5, 405, 500, 990], [495, 10, 990, 990]]
        questions = [{"stem": stem, "options": [], "figures": [], "bbox": box}
                     for stem, box in zip(("左上", "左下", "右栏"), boxes)]
        self.send.return_value = response(questions)
        row = core.parse_image(self.image, "a", with_figures=True)
        validate_result(row)
        self.assertEqual(row["status"], "ok")
        self.assertEqual([(q["stem"], q["bbox"], q["figures"]) for q in row["questions"]],
                         [(q["stem"], q["bbox"], []) for q in questions])

    def test_legacy_or_invalid_question_bbox_keeps_text_and_figures(self):
        figures = [{"bbox": [10, 20, 300, 400], "caption": "表格"}]
        legacy = {"stem": "题", "options": ["甲"], "figures": figures}
        bad_boxes = [None, {}, [0, 0, 10], [0, False, 10, 20], [0, 0, 10, "20"], [0, 0, 10, float("nan")],
                     [-1, 0, 10, 20], [0, 0, 1001, 20], [1, 0, 1, 20], [0, 20, 10, 10]]
        for fields in ({}, *({"bbox": box} for box in bad_boxes)):
            with self.subTest(fields=fields):
                self.send.return_value = response([{**legacy, **fields}])
                row = core.parse_image(self.image, "a", with_figures=True)
                validate_result(row)
                self.assertEqual(row["status"], "review")
                self.assertIn("整题", row["notice"])
                question, = row["questions"]
                self.assertIsNone(question["bbox"])
                for key, value in legacy.items():
                    self.assertEqual(question[key], value)

    def test_layout_full_page_and_heavy_overlap_warn_but_keep_siblings(self):
        second = {"stem": "第二题", "options": [], "figures": [], "bbox": [30, 500, 450, 850]}
        for box, expected in (([0, 0, 1000, 1000], None), ([5, 5, 995, 995], None),
                              ([10, 10, 500, 800], [10, 10, 500, 800])):
            with self.subTest(box=box):
                self.send.return_value = response([{**second, "stem": "第一题", "bbox": box}, second])
                row = core.parse_image(self.image, "a", with_figures=True)
                self.assertEqual(row["status"], "review")
                self.assertEqual([q["bbox"] for q in row["questions"]], [expected, second["bbox"]])

    def test_layout_cross_question_figure_overlap_keeps_both_claims(self):
        crop = [410, 300, 590, 600]
        first = {"stem": "左题", "options": [], "bbox": [0, 0, 600, 1000],
                 "figures": [{"bbox": crop, "caption": "图甲"}, {"bbox": [420, 310, 460, 350], "caption": "局部"}]}
        for other, status in ((crop, "review"), ([430, 320, 610, 620], "review"), ([580, 300, 800, 600], "ok")):
            with self.subTest(other=other):
                second = {"stem": "右题", "options": [], "bbox": [400, 0, 1000, 1000],
                          "figures": [{"bbox": other, "caption": "图乙"}]}
                self.send.return_value = response([first, second])
                row = core.parse_image(self.image, "a", with_figures=True)
                self.assertEqual(row["status"], status)
                for actual, expected in zip(row["questions"], [first, second], strict=True):
                    for key, value in expected.items():
                        self.assertEqual(actual[key], value)

    def test_layout_figure_conflict_allows_small_edge_errors(self):
        box = [50, 10, 490, 700]
        for crop, status in (([480, 300, 495, 500], "ok"), ([600, 300, 900, 500], "review"),
                             ([300, 300, 800, 500], "review")):
            with self.subTest(crop=crop):
                figures = [{"bbox": crop, "caption": "图"}]
                self.send.return_value = response([{"stem": "题", "options": [], "figures": figures, "bbox": box}])
                row = core.parse_image(self.image, "a", with_figures=True)
                self.assertEqual(row["status"], status)
                question, = row["questions"]
                self.assertEqual(question["bbox"], box)
                self.assertEqual(question["figures"], figures)

    def test_invalid_figures_warn_without_losing_text_or_valid_crops(self):
        valid = {"bbox": [10, 20, 300, 400], "caption": "表格"}
        bad_boxes = [None, [0, 1], [0, 0, 1, 2, 3], [False, 0, 1, 1], [0, 0, "1", 1],
                     [0, 0, 1, float("nan")], [-1, 0, 100, 100], [0, 0, 1001, 100],
                     [1, 2, 1, 3], [0, 10, 1, 5]]
        bad_figures = [None, {}, {**valid, "caption": " "}, {"bbox": valid["bbox"]},
                       *({**valid, "bbox": box} for box in bad_boxes)]
        for fields in ({}, {"figures": None}, {"figures": {}},
                       *({"figures": [bad, valid]} for bad in bad_figures)):
            with self.subTest(fields=fields):
                self.send.return_value = response([{"stem": "$O_a$", "options": ["甲"],
                                                    "bbox": [0, 0, 400, 500], **fields}])
                row = core.parse_image(self.image, "a", with_figures=True)
                validate_result(row)
                self.assertEqual(row["status"], "review")
                self.assertIn("配图", row["notice"])
                question, = row["questions"]
                self.assertEqual(question["stem"], "$O_a$")
                self.assertEqual(question["options"], ["甲"])
                self.assertEqual(question["figures"], [valid] if fields.get("figures") else [])
        self.assertTrue(all(log["status"] == "review" for log in self.logs()))

    def test_figures_opt_in_review_and_rejection(self):
        question = {"stem": "题", "options": [], "figures": [], "bbox": [0, 0, 1000, 1000]}
        self.send.side_effect = [response([question]), response([question], review=True),
                                 response([]), response([question])]
        for status in ("ok", "review", "rejected"):
            row = core.parse_image(self.image, "a", with_figures=True)
            self.assertEqual(row["status"], status)
            if status == "review":
                self.assertIn("配图", row["notice"])
        legacy = core.parse_image(self.image, "a")
        self.assertEqual(legacy["meta"]["error_type"], "invalid_response")
        self.assertEqual(legacy["meta"]["effort"], "high")

    def test_order_review_usage_and_private_logs(self):
        self.send.return_value = response([
            {"stem": "原文 $\\frac{1}{2}$", "options": ["A. 甲", "B. 乙"]},
            {"stem": "下一题", "options": []},
        ], review=True)
        row = core.parse_image(self.image, "private-id")
        self.assertEqual(row["status"], "review")
        self.assertTrue(row["is_valid_question"])
        self.assertEqual(row["question_count"], 2)
        self.assertEqual(row["schema_version"], "1.0")
        self.assertEqual(row["questions"][0], {
            "stem": "原文 $\\frac{1}{2}$", "options": ["甲", "乙"],
            "question_id": "private-id#1", "order": 1, "option_labels": ["A", "B"],
        })
        meta = row["meta"]
        self.assertEqual((meta["input_tokens"], meta["output_tokens"]), (100, 30))
        self.assertAlmostEqual(meta["cost_usd"], 0.00035)
        log, = self.logs()
        self.assertEqual(log["trace_id"], meta["trace_id"])
        self.assertEqual(len(log["image_sha256"]), 64)
        self.assertEqual(log["prompt_version"], core.PROMPT_VERSION)
        self.assertTrue(log["timestamp_utc"].endswith("+00:00"))
        self.assertEqual(log["http_status"], 200)
        self.assertIsNone(log["timeout_reason"])
        self.assertEqual((log["input_usd_per_m"], log["output_usd_per_m"]), (2, 5))
        for secret in ("private-id", "原文", "fake-private-key", "example.invalid", "base64"):
            self.assertNotIn(secret, str(log))

    def test_only_clear_group_labels_are_removed(self):
        unchanged = [
            ["A、C", "A、D", "B、C", "B、D"], ["A、C", "B、D"], ["A:B=2:3", "B:A=3:2"],
            ["A、C两点重合", "B、D两点重合"],
            ["(a)+(b)", "(b)+(a)"], ["(A)+(B)", "(B)+(C)"], ["A. 甲", "（B）乙"],
            ["A. 甲"], ["B. 甲", "C. 乙"], ["A. 甲", "C. 乙"], ["A. 甲", "B."],
        ]
        clear = [["A、甲", "B、乙"], ["（A）甲", "（B）乙"]]
        self.send.return_value = response([{"stem": "题", "options": opts} for opts in unchanged + clear])
        row = core.parse_image(self.image, "a")
        self.assertEqual([q["options"] for q in row["questions"]], unchanged + [["甲", "乙"]] * 2)

    def test_normalize_tex_only_single_dollars(self):
        text = r"O_a $O_a+x^2y+\mu_0 I$ $$x_2$$ \$5 $a\_b\^c+u^{v}+x_{12}+\$z_4$ $x_1"
        expected = r"O_a $O_{a}+x^{2}y+\mu_{0} I$ $$x_2$$ \$5 $a\_b\^c+u^{v}+x_{12}+\$z_{4}$ $x_1"
        self.assertEqual(core.normalize_tex(text), expected)
        self.assertEqual(core.normalize_tex(expected), expected)
        self.assertEqual(core.normalize_tex("$5 $$x_2$$ $x_中文+y_1z$"), "$5 $$x_2$$ $x_中文+y_{1}z$")

    def test_normalize_adjacent_inline_formulas(self):
        text = r"求$x_1$$\theta^2$$y_3$的值"
        self.assertEqual(core.normalize_tex(text), r"求$x_{1}$$\theta^{2}$$y_{3}$的值")
        self.assertEqual(core.normalize_tex(text, enabled=False), text)

    def test_raw_tex_changes_only_postprocessing(self):
        questions = [{"stem": "题\n$x^2$", "options": ["$O_a$"]}]
        self.send.side_effect = [response(questions), response(questions)]
        normal = core.parse_image(self.image, "a")
        raw = core.parse_image(self.image, "b", raw_tex=True)
        derived = {"order": 1, "option_labels": ["A"]}
        self.assertEqual(normal["questions"], [{
            **derived, "question_id": "a#1", "stem": "题\n$x^{2}$", "options": ["$O_{a}$"],
        }])
        self.assertEqual(raw["questions"], [{**derived, "question_id": "b#1", **questions[0]}])
        self.assertEqual(*[call.args[0].data for call in self.send.call_args_list])
        self.assertEqual([row["meta"]["normalize_tex"] for row in (normal, raw)], [True, False])
        self.assertEqual([log["normalize_tex"] for log in self.logs()], [True, False])

    def test_multiline_display_tex_is_preserved(self):
        block = "$$\na_1\n- b_2\n$$"
        for raw in (False, True):
            with self.subTest(raw=raw):
                self.send.return_value = response([{"stem": block, "options": [block.replace("\n", "\r\n")]}])
                row = core.parse_image(self.image, "a", raw_tex=raw)
                self.assertEqual(row["status"], "ok")
                self.assertEqual(row["questions"][0]["stem"], block)
                self.assertEqual(row["questions"][0]["options"], [block.replace("\n", "\r\n")])

    def test_control_characters_are_not_silently_repaired(self):
        for bad in ("\b甲", "甲\x1f", "\x7f乙", "\x85甲", "$\frac12$", "$\theta$", "$\rho$", "$\nu$",
                    "求$x$$\theta$的值", "求$x$$\nu$的值", "$a\n- b$", "$$\nu$$", "$$\n\theta\n$$"):
            for raw in (False, True):
                with self.subTest(bad=bad, raw=raw):
                    self.send.return_value = response([{"stem": "题", "options": [bad]}])
                    row = core.parse_image(self.image, "a", raw_tex=raw)
                    self.assertEqual(row["status"], "error")
                    self.assertEqual(row["meta"]["error_type"], "invalid_response")

    def test_rate_limit_once_unknown_total(self):
        limited = HTTPError("private", 429, "secret", {}, None)
        self.send.side_effect = [limited, response([{"stem": "题", "options": []}])]
        with patch.object(core.time, "sleep") as sleep:
            row = core.parse_image(self.image, "a")
            sleep.assert_called_once_with(1)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["meta"]["attempts"], 2)
        for key in ("input_tokens", "output_tokens", "cost_usd"):
            self.assertIsNone(row["meta"][key])
        first, second = self.logs()
        fields = ("attempt", "http_status", "input_tokens", "output_tokens", "cost_usd", "error_type", "elapsed_ms")
        self.assertEqual(row["meta"]["attempt_usage"], [{k: log[k] for k in fields} for log in (first, second)])
        self.assertEqual(first["error_type"], "rate_limit")
        self.assertIsNone(first["cost_usd"])
        self.assertAlmostEqual(second["cost_usd"], 0.00035)
        self.assertNotIn("secret", str([row, first, second]))

    def test_retry_after_seconds_and_bound(self):
        self.send.side_effect = [HTTPError("private", 429, "secret", {"Retry-After": "4"}, None),
                                 response([]), HTTPError("private", 429, "secret", {"Retry-After": "300"}, None)]
        with patch.object(core.time, "sleep") as sleep:
            self.assertEqual(core.parse_image(self.image, "a")["status"], "rejected")
            row = core.parse_image(self.image, "b")
            sleep.assert_called_once_with(4)
        self.assertEqual(row["status"], "error")
        self.assertIn("过长", row["notice"])
        self.assertEqual([log["http_status"] for log in self.logs()], [429, 200, 429])
        self.assertNotIn("secret", str(self.logs()))

    def test_heartbeat_deadline_and_safe_notices(self):
        self.send.side_effect = [io.BytesIO(b": ping\n" * 30), URLError(TimeoutError("secret")),
                                 HTTPError("private", 401, "secret", {}, None),
                                 HTTPError("private", 503, "secret", {}, None)]
        with patch.object(core.time, "monotonic", side_effect=range(0, 1000, 10)):
            heartbeat = core.parse_image(self.image, "a")
        timeout, auth, service = [core.parse_image(self.image, "a") for _ in range(3)]
        self.assertEqual([log["timeout_reason"] for log in self.logs()], ["deadline", "socket", None, None])
        self.assertEqual([log["http_status"] for log in self.logs()], [200, None, 401, 503])
        for row in (heartbeat, timeout):
            self.assertIn("超时", row["notice"])
        self.assertIn("配置", auth["notice"])
        self.assertIn("服务暂不可用", service["notice"])
        self.assertNotIn("secret", str([self.logs(), timeout, auth, service]))

    def test_second_limit_stops(self):
        self.send.side_effect = [HTTPError("private", 429, "secret", {}, None) for _ in range(2)]
        with patch.object(core.time, "sleep"):
            row = core.parse_image(self.image, "a")
        self.assertEqual(row["status"], "error")
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(row["meta"]["error_type"], "rate_limit")
        self.assertEqual([a["http_status"] for a in row["meta"]["attempt_usage"]], [429, 429])

    def test_broken_stream_or_schema_is_not_rejection(self):
        for stream in (
            io.BytesIO(event("response.output_text.delta", delta='{"questions":[],"needs_review":false}')),
            io.BytesIO(event("response.failed", message="private")), io.BytesIO(b"data: invalid\n\n"),
            io.BytesIO(event("response.output_text.delta", delta='{"questions":[],"questions":[],"needs_review":false}')
                       + event("response.completed", response={})),
            response([{"stem": "", "options": []}]), response([{"stem": "题", "options": "A"}]),
            response([{"stem": "题", "options": [None]}]), response([], review="false"),
        ):
            with self.subTest(stream=stream):
                self.send.return_value = stream
                row = core.parse_image(self.image, "a")
                self.assertEqual(row["status"], "error")
                self.assertEqual(row["meta"]["error_type"], "invalid_response")
                self.assertEqual(row["questions"], [])
        self.assertAlmostEqual(self.logs()[-1]["cost_usd"], 0.00035)
        attempt, = row["meta"]["attempt_usage"]
        self.assertEqual(attempt["error_type"], "invalid_response")
        self.assertAlmostEqual(attempt["cost_usd"], 0.00035)

    def test_exact_model_pricing_and_legacy_fallback(self):
        self.env["VLM_PRICES_JSON"] = '{"fake-model":{"input":0,"output":2},"other":{"input":0.15,"output":0.5}}'
        for model, expected in ((None, 0.00006), ("other", 0.00003), ("OTHER", None)):
            self.send.return_value = response([])
            meta = core.parse_image(self.image, "a", model_override=model)["meta"]
            self.assertEqual(meta["cost_usd"], expected)
            self.assertEqual(meta["attempt_usage"][0]["cost_usd"], expected)
        self.env["VLM_PRICES_JSON"] = '{"other":{"input":1,"output":1}}'
        self.send.return_value = response([])
        self.assertAlmostEqual(core.parse_image(self.image, "a")["meta"]["cost_usd"], 0.00035)

    def test_invalid_prices_never_override_inference_or_expose_configuration(self):
        invalid = ["private-price", "[]", "[" * 2000 + "]" * 2000, '{"fake-model":{"input":1}}',
                   '{"fake-model":{"input":1,"output":2,"input":3}}',
                   '{"fake-model":{"input":1,"output":2},"fake-model":{"input":3,"output":4}}']
        for value in ("true", "-1", "null", '"private-price"', "NaN", "Infinity", "1e999", "1e-999", "9" * 5000):
            invalid.append('{"fake-model":{"input":' + value + ',"output":1}}')
        for raw in invalid:
            with self.subTest(raw=raw[:60]):
                self.env["VLM_PRICES_JSON"] = raw
                self.send.return_value = response([{"stem": "题", "options": []}])
                row = core.parse_image(self.image, "a")
                self.assertEqual(row["status"], "ok")
                for record in (row["meta"], self.logs()[-1]):
                    self.assertEqual(record["input_tokens"], 100)
                    for field in ("input_usd_per_m", "output_usd_per_m", "cost_usd"):
                        self.assertIsNone(record[field])
                    self.assertNotIn("private-price", str(record))

    def test_missing_usage_or_price(self):
        self.send.side_effect = [response([], usage=False), response([])]
        self.assertIsNone(core.parse_image(self.image, "a")["meta"]["cost_usd"])
        del self.env["VLM_INPUT_USD_PER_M"]
        self.assertIsNone(core.parse_image(self.image, "a")["meta"]["cost_usd"])

    def test_preflight_and_network_failure(self):
        self.send.side_effect = TimeoutError("secret")
        row = core.parse_image(self.image, "a")
        self.assertEqual(row["meta"]["error_type"], "network_error")
        self.assertNotIn("secret", str([row, self.logs()]))
        del self.env["VLM_API_KEY"]
        for data, reason in ((self.image, "configuration"), (b"invalid", "invalid_image")):
            row = core.parse_image(data, "a")
            self.assertEqual(row["meta"]["error_type"], reason)
            self.assertEqual(row["meta"]["attempts"], 0)
            self.assertEqual(row["meta"]["attempt_usage"], [])
        del self.env["VLM_MODEL"]
        row = core.parse_image(self.image, "a")
        self.assertEqual(row["status"], "error")
        self.assertEqual(row["meta"]["model"], "")
        with self.assertRaises(ValueError):
            core.parse_image(self.image, "a", "unknown")
        self.send.assert_called_once()

    def test_cli_effort_default_and_explicit_low(self):
        (self.root / "a.png").write_bytes(self.image)
        output = self.root / "out.jsonl"
        args = ["--images", str(self.root), "--output", str(output)]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            infer.main(args + ["--effort", "ultra"])
        self.assertFalse(output.exists())
        self.send.assert_not_called()
        self.env["VLM_MODEL"] = "gpt-6.3-astra"
        for flags, expected in (([], "ultra"), (["--effort", "low"], "low")):
            self.send.return_value = response([])
            self.assertEqual(infer.main(args + flags), 0)
            body = json.loads(self.send.call_args.args[0].data)
            self.assertEqual(body["reasoning"], {"effort": expected})
            self.assertEqual(json.loads(output.read_text())["meta"]["effort"], expected)
            self.assertEqual(self.logs()[-1]["effort"], expected)
            output.unlink()

    def test_cli_raw_tex_and_interval(self):
        for name in ("a.png", "b.png"):
            (self.root / name).write_bytes(self.image)
        output = self.root / "out.jsonl"
        args = ["--images", str(self.root), "--output", str(output), "--raw-tex", "--interval"]
        for bad in ("-1", "nan", "inf", "1e300", "oops"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                infer.main(args + [bad])
        self.assertFalse(output.exists())
        self.send.side_effect = [response([]), response([])]
        with patch.object(infer.time, "sleep") as sleep:
            self.assertEqual(infer.main(args + ["0.5"]), 0)
            sleep.assert_called_once_with(0.5)
        self.assertEqual([log["normalize_tex"] for log in self.logs()], [False, False])

    def test_cli_flush_continue_and_exclusive_output(self):
        for name, data in (("b.jpg", b"bad"), ("d.webp", picture("WEBP")), ("c.jpeg", picture("JPEG")),
                           ("a.PNG", self.image), ("ignored.txt", self.image)):
            (self.root / name).write_bytes(data)
        output = self.root / "out" / "result.jsonl"
        args = ["--images", str(self.root), "--output", str(output), "--profile", "small"]

        def send(*args, **kwargs):
            if self.send.call_count == 2:
                self.assertEqual(len(output.read_text().splitlines()), 2)
            return response([])

        self.send.side_effect = send
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(infer.main(args), 1)
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual([row["id"] for row in rows], list("abcd"))
            self.assertEqual([row["status"] for row in rows], ["rejected", "error", "rejected", "rejected"])
            self.assertTrue(all(row["meta"]["profile"] == "small" for row in rows))
            for existing in (output, self.root / "a.PNG", core.log_path()):
                before = existing.read_bytes()
                args[3] = str(existing)
                with self.assertRaises(SystemExit):
                    infer.main(args)
                self.assertEqual(existing.read_bytes(), before)

    def test_log_cannot_append_to_input_hardlink(self):
        source = self.root / "image.png"
        source.write_bytes(self.image)
        core.log_path().parent.mkdir()
        core.log_path().hardlink_to(source)
        self.send.return_value = response([])
        row = core.parse_image(self.image, "a")
        self.assertFalse(row["meta"]["log_written"])
        self.assertEqual(source.read_bytes(), self.image)

    def test_cli_duplicate_ids(self):
        (self.root / "same.png").write_bytes(self.image)
        (self.root / "same.jpg").write_bytes(self.image)
        output = self.root / "out.jsonl"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            infer.main(["--images", str(self.root), "--output", str(output)])
        self.assertFalse(output.exists())
        self.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
