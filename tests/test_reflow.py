import re
import unittest

from reflow import reflow_text, web_result


class ReflowTests(unittest.TestCase):
    def test_chinese_physical_wraps(self):
        cases = [
            ("9 丁丁调查了二年级小朋友们最喜欢的课程，每个人必须选且只选一种．在这些小朋友中，最喜欢语文的小\n朋友有______人．",
             "9 丁丁调查了二年级小朋友们最喜欢的课程，每个人必须选且只选一种．在这些小朋友中，最喜欢语文的小朋友有______人．"),
            ("图书馆有 \r\n  30本书\r\n，借出5\n本，还剩\n______本。", "图书馆有30本书，借出5本，还剩______本。"),
            ("每名同学最多只能参加一次比赛。\n请计算一共需要安排多少场比赛。",
             "每名同学最多只能参加一次比赛。请计算一共需要安排多少场比赛。"),
            ("边长为$a=$\n$3$厘米", "边长为$a=$ $3$厘米"),
            ("选择 happy\nbirthday 的含义", "选择 happy birthday 的含义"),
            ("（1）先算出每\n班人数。\n（2）再求总\n数。", "（1）先算出每班人数。\n（2）再求总数。"),
            ("一共有\n多少人\n{{fig:1}}\n{{fig:2}}{{fig:3}}\n他们都\n选了什么？",
             "一共有多少人\n{{fig:1}}\n{{fig:2}}{{fig:3}}\n他们都选了什么？"),
        ]
        for before, after in cases:
            with self.subTest(before=before):
                result = reflow_text(before)
                self.assertEqual(result, after)
                self.assertEqual(re.sub(r"\s", "", result), re.sub(r"\s", "", before))
                self.assertEqual(reflow_text(result), result)

    def test_display_wraps_only_stop_at_figure_edges(self):
        for before, after in (
            ("小\n朋友有______人．{{fig:1}}\n下文", "小朋友有______人．{{fig:1}}\n下文"),
            ("上文\n{{fig:1}}题干中的小\n朋友", "上文\n{{fig:1}}题干中的小朋友"),
        ):
            with self.subTest(before=before):
                row = {"questions": [{"display": {"stem_md": before}}]}
                self.assertEqual(web_result(row)["questions"][0]["display"]["stem_md"], after)
                self.assertEqual(reflow_text(after), after)

    def test_structural_breaks(self):
        for text in (
            "第一段\r\n \r\n第二段", "第一句。\n第二句。", "题干\n1. 第一题\n2．第二题\n③第三题",
            "问题\n(1) 计算\n（2）填空\nA. 选项甲\nB. 选项乙", "采购清单\n- 苹果\n- 梨",
            "姓名 | 得分\n---|---\n小明 | 90", "原文\n> 第一行\n> 第二行\n下文",
            "题目\n```text\n代码甲\n代码乙\n```\n下文", "题目\n    缩进代码\n    更多代码",
            "第一行  \r\n第二行\\\n第三行", "先看图\n{{fig:1}} {{fig:2}}\n{{fig:3}}\n再回答",
            "请计算\n$x + y = 2$\n求结果", "已知\n$$\n\\text{甲}\n\\text{乙}\n$$\n求值",
            "已知\n\\begin{aligned}\n甲项\n乙项\n\\end{aligned}\n求值",
            "题目\nx+y=3\n求和", "床前明月光，\n疑是地上霜。\n举头望明月，\n低头思故乡。",
            "请朗读下列古诗：\n白日依山尽，黄河入海流。\n欲穷千里目，更上一层楼。",
        ):
            with self.subTest(text=text):
                self.assertEqual(reflow_text(text), text)

    def test_legacy_non_text_values_pass_through(self):
        for row in (None, {}, {"questions": False}, {"questions": [None, 3, {"stem": [], "options": [1, {}],
                    "display": {"stem_md": False, "options_md": None}}, {"display": []}]}):
            self.assertEqual(web_result(row), row)
