#!/usr/bin/env python3
"""Generated fixtures only; optional real PDFs are supplied at invocation.

Run with bundled Python. --latest-report asserts the independently audited
20.8% significant / 7.0% suspected regression without embedding manuscript text.
--real-report PATH RATE AI_CHARS TOTAL_CHARS SUSPECTED_CHARS SUSPECTED_RATE
may be repeated for old-format reports. No private full-text fixture is stored.
"""
from __future__ import annotations
import argparse
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import fitz

SCRIPT = Path(__file__).with_name("extract_cnki_aigc_report.py")
spec = importlib.util.spec_from_file_location("cnki_extractor", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def put(page, y, text, color=(0, 0, 0), x=25):
    page.insert_text((x, y), text, fontsize=10, fontname="china-s", color=color)


def make_pdf(path, *, suspected_color=(217/255,158/255,76/255),
             body_marker=True, suspect_body=True, extra_unknown=False):
    doc = fitz.open()
    p = doc.new_page()
    for y, text in [(30,"NO:CNKIAIGCTEST_123"), (45,"检测时间：2026-11-18 02:08:48"),
                    (65,"AI特征值：20.8%"), (80,"AI特征字符数：992"), (95,"总字符数：4762"),
                    (110,"AIGC片段分布图"), (125,"AI特征值：99.9%"),
                    (140,"AI特征字符数：951"), (160,"片段指标列表"),
                    (180,"1 片段1 332 疑似 7.0%"), (195,"2 片段2 992 显著 20.8%")]:
        put(p, y, text)
    # Cover decoration/legend colors must never become manuscript content.
    put(p, 220, "ORANGE_METADATA", suspected_color)
    put(p, 240, "RED_METADATA", (1,0,0))
    if body_marker: put(p, 280, "原文内容")
    put(p, 310, "BODY_SIGNIFICANT", (1,0,0))
    if suspect_body: put(p, 340, "BODY_SUSPECTED", suspected_color)
    put(p, 370, "BODY_UNMARKED")
    if extra_unknown: put(p, 400, "UNKNOWN_MARKED", (.65,.1,.8))
    put(p, 430, "100%", (1,0,0))  # An ordinary numeric body sentence, not a side note.
    put(p, 430, "20.8%(992)", (1,0,0), x=495)
    put(p, 490, "https://cx.cnki.net", (1,0,0))
    put(p, 810, "— 1 —", (1,0,0))
    p = doc.new_page()
    put(p, 45, "NO:CNKIAIGCFOOTER_456", (1,0,0))
    put(p, 80, "BODY_AFTER_SIDE_NOTE", (1,0,0))
    put(p, 105, "作者简介：合成样本", (1,0,0))
    put(p, 130, "说明：", (0,0,1))
    put(p, 155, "ORANGE_REPORT_NOTES", suspected_color)
    put(p, 180, "RED_REPORT_NOTES", (1,0,0))
    doc.save(path)
    doc.close()


class ExtractorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)/"synthetic.pdf"
    def tearDown(self): self.tmp.cleanup()
    def report(self, **kwargs):
        make_pdf(self.path, **kwargs)
        return m.extract_report(self.path)
    def codes(self, report): return {w["code"] for w in report["warnings"]}
    def all_body(self, report): return "\n".join(s["text"] for s in report["body_segments"])

    def test_summary_table_body_scope_and_cross_page(self):
        r = self.report()
        self.assertEqual((r["overall_ai_rate"],r["ai_chars"],r["total_chars"]), ("20.8%","992","4762"))
        self.assertEqual((r["suspected_summary"]["reported_chars"],r["suspected_summary"]["reported_rate"]),(332,"7.0%"))
        self.assertIn("99.9%",r["all_ai_rates_seen"])
        self.assertEqual([s["kind"] for s in r["segments"]],["suspected","significant"])
        self.assertFalse(r["segments"][0]["counted_in_displayed_rate"])
        body = self.all_body(r)
        for text in ["BODY_SIGNIFICANT","BODY_SUSPECTED","BODY_AFTER_SIDE_NOTE","作者简介","100%"]:
            self.assertIn(text,body)
        for text in ["METADATA","20.8%(992)","NO:","https://","REPORT_NOTES","— 1 —"]:
            self.assertNotIn(text,body)
        self.assertTrue(any(s["pages"]==[1,2] for s in r["body_segments"]))
        self.assertGreater(r["color_inventory"]["#d99e4c"]["body_chars"],0)
        self.assertGreater(r["color_inventory"]["#d99e4c"]["excluded_chars"],0)
        self.assertEqual(len(r["pdf_sha256"]),64)
        self.assertEqual(r["detect_time"],"2026-11-18 02:08:48")
        self.assertEqual(r["report_id"],"CNKIAIGCTEST_123")
        self.assertFalse(r["review_required"])
        self.assertNotEqual(r["suspected_summary"]["reported_chars"], r["suspected_summary"]["observed_nonspace_chars"])

    def test_marked_suspected_missing_is_not_hidden_by_significant_success(self):
        r = self.report(suspect_body=False)
        missing = [w for w in r["warnings"] if w["code"]=="MARKED_BODY_MISSING"]
        self.assertEqual([w["kind"] for w in missing],["suspected"])
        self.assertEqual(r["suspected_summary"]["status"],"body_missing")
        self.assertGreater(r["significant_summary"]["observed_nonspace_chars"],0)

    def test_new_orange_shade_is_heuristic_not_silently_trusted(self):
        r = self.report(suspected_color=(.98,.64,.3))
        self.assertIn("HEURISTIC_BODY_COLOR",self.codes(r))
        self.assertGreater(r["suspected_summary"]["observed_nonspace_chars"],0)

    def test_unknown_color_warns_and_does_not_guess_kind(self):
        r = self.report(suspect_body=False,extra_unknown=True)
        self.assertIn("UNKNOWN_BODY_COLOR",self.codes(r))
        self.assertIn("MARKED_BODY_MISSING",self.codes(r))
        self.assertNotIn("UNKNOWN_MARKED",self.all_body(r))

    def test_unrecognized_body_boundary_keeps_cover_out(self):
        r = self.report(body_marker=False)
        self.assertIn("BODY_BOUNDARY_UNCERTAIN",self.codes(r))
        self.assertIn("MARKED_BODY_MISSING",self.codes(r))
        self.assertEqual(self.all_body(r),"")
        self.assertEqual(r["suspected_summary"]["reported_chars"],332)

    def test_compact_gray_explicit_types_and_biography(self):
        text = ("NO. 1\n片段1 字符数：20 AI特征：疑似 7.0%\n合成片段甲\n"
                "NO. 2 片段2 字符数:30 AI特征:显著 20.8%\n合成片段乙\n作者简介：合成作者\n"
                "说明：\n报告说明不属于正文")
        parts=m._extract_compact_segments(text)
        self.assertEqual([x["label"] for x in parts],["疑似","显著"])
        self.assertIn("作者简介",parts[1]["text"])
        self.assertNotIn("报告说明",parts[1]["text"])
        doc=fitz.open();p=doc.new_page()
        pdf_text="片段指标列表\n1 片段1 20 疑似 7.0%\n2 片段2 30 显著 20.8%\n片段详情\n"+text
        for i,line in enumerate(pdf_text.splitlines()): put(p,30+i*25,line,(.3,.3,.3))
        doc.save(self.path);doc.close()
        r=m.extract_report(self.path)
        self.assertEqual(r["suspected_summary"]["reported_chars"],20)
        self.assertEqual({s["kind"] for s in r["body_segments"]},{"significant","suspected"})
        self.assertNotIn("MARKED_BODY_MISSING",self.codes(r))
        self.assertNotIn("SEGMENT_TABLE_INCOMPLETE",self.codes(r))

    def test_partial_table_does_not_mean_zero_suspected(self):
        warnings=[]
        segments,complete=m._segment_metadata("片段指标列表\n1 片段1 30 显著 3.0%\n2 片段2 40 疑似\n原文内容",[],warnings)
        self.assertFalse(complete)
        self.assertIsNone(m._summary(segments,"suspected",complete)["reported_chars"])
        self.assertIn("SEGMENT_TABLE_INCOMPLETE",{w["code"] for w in warnings})

    def test_table_shares_sum_without_using_regional_rates(self):
        warnings=[]
        segments,complete=m._segment_metadata("片段指标列表\n1 片段1 30 疑似 3.0%\n2 片段2 40 疑似 4.0%\n原文内容",[],warnings)
        self.assertEqual(m._summary(segments,"suspected",complete)["reported_rate"],"7.0%")

    def test_missing_global_summary_does_not_use_regional_values(self):
        doc=fitz.open();p=doc.new_page()
        for i,line in enumerate(["AIGC 片段分布图","AI特征值：99.9%","AI特征字符数：951",
                                  "片段指标列表","1 片段1 332 疑似 7.0%","原文内容"]):
            put(p,30+i*25,line)
        put(p,220,"SUSPECTED_BODY",(217/255,158/255,76/255))
        doc.save(self.path);doc.close()
        r=m.extract_report(self.path)
        self.assertIsNone(r["overall_ai_rate"])
        self.assertIsNone(r["ai_chars"])
        self.assertEqual(r["suspected_summary"]["reported_rate"],"7.0%")
        self.assertIn("GLOBAL_SUMMARY_INCOMPLETE",self.codes(r))
        self.assertIsNone(r["suspected_summary"]["counted_in_displayed_rate"])
        self.assertTrue(all(s["counted_in_displayed_rate"] is None for s in r["segments"]))

    def test_global_segment_mismatch_leaves_counting_relationship_unconfirmed(self):
        doc=fitz.open();p=doc.new_page()
        for i,line in enumerate(["AI特征值：10.0%","AI特征字符数：100","总字符数：1000",
                                "片段指标列表","1 片段1 60 显著 6.0%","2 片段2 40 疑似 4.0%","原文内容"]):
            put(p,30+i*25,line)
        put(p,230,"SIGNIFICANT_BODY",(1,0,0))
        put(p,260,"SUSPECTED_BODY",(217/255,158/255,76/255))
        doc.save(self.path);doc.close()
        r=m.extract_report(self.path)
        self.assertIn("SUMMARY_SEGMENT_MISMATCH",self.codes(r))
        self.assertFalse(r["counting_relation_verified"])
        self.assertTrue(all(s["counted_in_displayed_rate"] is None for s in r["segments"]))
        self.assertIsNone(r["significant_summary"]["counted_in_displayed_rate"])
        self.assertIsNone(r["suspected_summary"]["counted_in_displayed_rate"])
        self.assertEqual(r["overall_ai_rate"],"10.0%")
        self.assertEqual(r["significant_summary"]["reported_rate"],"6.0%")
        self.assertEqual(r["significant_summary"]["rate_basis"],"sum_of_reported_segment_shares")

    def test_auto_engine_import_failure_uses_warned_fallback(self):
        make_pdf(self.path)
        with patch.object(m,"_fitz_pages",side_effect=ImportError("synthetic unavailable engine")):
            r=m.extract_report(self.path)
        self.assertEqual(r["engine"],"pypdf")
        self.assertIn("LOW_CONFIDENCE_FALLBACK",self.codes(r))

    def test_markdown_and_cli_strict_output(self):
        r=self.report(suspect_body=False)
        stream=io.StringIO();m.print_markdown(r,stream)
        self.assertIn("Suspected Manuscript Text",stream.getvalue())
        self.assertIn("332 chars, 7.0%",stream.getvalue())
        out=Path(self.tmp.name)/"out.json"
        proc=subprocess.run([sys.executable,str(SCRIPT),str(self.path),"--strict","--output",str(out)],capture_output=True,text=True)
        self.assertEqual(proc.returncode,2,proc.stderr)
        self.assertEqual(json.loads(out.read_text())["suspected_summary"]["status"],"body_missing")

    def test_pypdf_fallback_retains_compat_fields_and_warns(self):
        make_pdf(self.path)
        r=m.extract_report(self.path,engine="pypdf")
        self.assertIn("LOW_CONFIDENCE_FALLBACK",self.codes(r))
        for page in r["pages"]:
            for key in ["page","chars","red_chars","red_text","red_runs","suspected_text"]:
                self.assertIn(key,page)
        self.assertIn("BODY_SUSPECTED",self.all_body(r))
        self.assertNotIn("ORANGE_METADATA",self.all_body(r))


def real_regressions(latest, reports):
    cases=[]
    if latest: reports.append([latest,"20.8%","992","4762","332","7.0%"])
    for i,(path,rate,ai,total,sus,sus_rate) in enumerate(reports,1):
        r=m.extract_report(Path(path))
        assert (r["overall_ai_rate"],r["ai_chars"],r["total_chars"])==(rate,ai,total)
        assert (r["suspected_summary"]["reported_chars"],r["suspected_summary"]["reported_rate"])==(int(sus),sus_rate)
        assert not r["review_required"],r["warnings"]
        body="\n".join(s["text"] for s in r["body_segments"])
        assert not __import__("re").search(r"\d+(?:\.\d+)?%\(\d+\)",body)
        assert "NO:CNKI" not in body and "https://cx.cnki.net" not in body
        if latest and Path(path)==Path(latest):
            assert r["suspected_summary"]["observed_nonspace_chars"]==326
            assert r["significant_summary"]["observed_nonspace_chars"]==913
            assert any(s["kind"]=="significant" and s["pages"]==[5,6] and "作者简介" in s["text"] for s in r["body_segments"])
        cases.append({"case":i,"rate":rate,"ai_chars":int(ai),"suspected_chars":int(sus),"warnings":len(r["warnings"])})
    print(json.dumps({"real_report_regressions":cases},ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latest-report")
    parser.add_argument("--real-report",nargs=6,action="append",default=[])
    args=parser.parse_args()
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ExtractorTests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful(): raise SystemExit(1)
    real_regressions(args.latest_report,args.real_report)
