"""Synthetic report/DOCX pairs for report binding and observed label transitions."""
from decimal import Decimal
import shutil
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import fitz

from compare_retests import anchored_marks, compare, compare_units, marked_blocks
from inspect_docx import w
from test_extract_cnki_aigc_report import put


def paragraph(parent, text):
    ET.SubElement(ET.SubElement(ET.SubElement(parent, w("p")), w("r")), w("t")).text = text


def manuscript(path, *, mistake=False):
    body = ET.Element(w("body"))
    for s in ("合成标题", "合成作者", "【内容摘要】校验样本", "合成段落有据" if not mistake else "合成段落有误"):
        paragraph(body, s)
    table = ET.SubElement(body, w("tbl"))
    cell = ET.SubElement(ET.SubElement(table, w("tr")), w("tc"))
    paragraph(cell, "表格文字")
    paragraph(body, "参考文献：")
    paragraph(body, "[1]不在报告范围")
    paragraph(body, "作者简介：合成")
    document = ET.Element(w("document"))
    document.append(body)
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", ET.tostring(document, encoding="utf-8"))


def report(path, new, uncertain=False):
    red, gray = (230 / 255, 1 / 255, 17 / 255), (.25, .25, .25)
    unknown = (.7, .2, .75)
    with fitz.open() as pdf:
        p = pdf.new_page()
        ai, total = (2502, 4209) if new else (1795, 4254)
        for j,s in enumerate(["AI特征值：" + ("59.4%" if new else "42.2%"),
                              f"AI特征字符数：{ai}", f"总字符数：{total}",
                              "片段指标列表", f"1 片段1 {ai} 显著 " + ("59.4%" if new else "42.2%"),
                              "原文内容"]):
            put(p, 30 + 24 * j, s)
        put(p, 204, "【内容摘要】 校验样本", red)
        put(p, 229, "合成段落有据", red if new else gray)
        put(p, 254, "表格文字", unknown if uncertain else red)
        put(p, 279, "作者简介：合成", gray)
        put(p, 311, "说明：")
        put(p, 338, "报告须知", red)
        pdf.save(path)


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.old, self.new, self.docx = (root / n for n in ("old.pdf", "new.pdf", "sample.docx"))
        report(self.old, False)
        report(self.new, True)
        manuscript(self.docx)

    def test_binds_ordered_table_and_omitted_references_and_tracks_unchanged_words(self):
        result = compare(self.old, self.new, self.docx, self.docx)
        self.assertEqual(result["current"]["docx_binding"]["matched_units"], 4)
        self.assertEqual(result["reported_delta"]["ai_chars_change"], 707)
        self.assertEqual(result["reported_delta"]["denominator_only_pp_at_old_ai_chars"], 0.45)
        self.assertEqual(result["reported_delta"]["displayed_percentage_point_change"], 17.2)
        self.assertEqual(result["unchanged_text_mark_transitions"]["unmarked->significant"], 6)
        self.assertTrue(any(row["unit"] == "t0.r0.c0" for row in result["units_touching_marks"]))

    def test_duplicate_pdf_with_different_filename(self):
        shutil.copyfile(self.old, self.new)
        result = compare(self.old, self.new)
        self.assertEqual(result["report_relation"], "identical_pdf")
        self.assertEqual(result["reported_delta"]["ai_chars_change"], 0)

    def test_contiguous_blocks_keep_boundaries_and_label_types(self):
        blocks = marked_blocks("甲乙丙丁戊己庚", [
            "unmarked", "significant", "significant", "suspected", "unmarked", "significant", "significant",
        ])
        self.assertEqual([(b["kind"], b["start_offset"], b["local_nonspace_chars"],
                           b["start_anchor"], b["end_anchor"]) for b in blocks], [
            ("significant", 1, 2, "乙丙", "乙丙"),
            ("suspected", 3, 1, "丁", "丁"),
            ("significant", 5, 2, "己庚", "己庚"),
        ])

    def test_mismatching_character_never_gets_automatic_mark_map(self):
        manuscript(self.docx, mistake=True)
        result = compare(self.old, self.new, current_docx=self.docx)
        self.assertEqual(result["current"]["docx_binding"]["status"], "no_exact_body_match")
        self.assertEqual(result["units_touching_marks"], [])
        self.assertEqual(result["reported_delta"]["total_chars_change"], -45)

    def test_unknown_color_disables_mapping(self):
        report(self.new, True, uncertain=True)
        result = compare(self.old, self.new, current_docx=self.docx)
        self.assertEqual(result["current"]["docx_binding"]["status"], "review_required")
        self.assertEqual(result["unchanged_text_mark_transitions"], {})
        self.assertIsNone(result["current_marked_blocks"])

    def test_report_scope_works_even_when_word_copy_does_not_bind(self):
        manuscript(self.docx, mistake=True)
        result = compare(self.old, self.new, current_docx=self.docx,
                         scopes=[("案例", "合成段落", "作者简介：")], target_percent=Decimal("10"))
        self.assertEqual(result["current"]["docx_binding"]["status"], "no_exact_body_match")
        self.assertEqual(result["units_touching_marks"], [])
        scope = result["report_scopes"][0]
        self.assertEqual(scope["previous"]["local_marks"], {"significant": 4, "unmarked": 6})
        self.assertEqual(scope["current"]["local_marks"], {"significant": 10})
        self.assertEqual(scope["local_significant_change"], 6)
        self.assertEqual(result["target_gap"]["maximum_significant_chars"], 420)
        self.assertEqual(result["target_gap"]["required_net_reduction_of_significant_chars"], 2082)

    def test_scope_requires_unique_nonoverlapping_anchors(self):
        text = "甲一甲乙"
        for start, end in (("甲", "乙"), ("乙", "一"), ("甲乙", "乙"), ("丙", "乙")):
            with self.subTest(start=start, end=end):
                self.assertEqual(anchored_marks(text, ["unmarked"] * 4, start, end)["status"],
                                 "anchors_missing_ambiguous_or_out_of_order")

    def test_repeated_current_text_is_not_counted_twice(self):
        _, transitions = compare_units([("p0", "重复"), ("p1", "重复")],
                                      ["significant"] * 4, "重复", ["unmarked"] * 2, [])
        self.assertEqual(transitions, {})


if __name__ == "__main__":
    unittest.main()
