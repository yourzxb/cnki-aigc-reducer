#!/usr/bin/env python3
"""Compare reported CNKI metrics and trace colors on exactly matched DOCX text."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import hashlib
from itertools import groupby
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from extract_cnki_aigc_report import extract_report
from inspect_docx import NS, text_of, w


REFERENCE_HEADING = re.compile(r"(?:参考文献|References)[：:]?", re.I)
POST_REFERENCE_HEADING = re.compile(r"(?:作者简介|作者信息|作者简介及联系方式)[：:]")
LABELS = {"significant": "显著", "suspected": "疑似", "unmarked": "未标识", "unknown": "未分类"}


def normalize(text):
    return re.sub(r"\s+", "", text)


def docx_units(path):
    with ZipFile(path) as archive:
        body = ET.fromstring(archive.read("word/document.xml")).find("w:body", NS)
        if body is None:
            raise ValueError("Missing DOCX body")
        units = []
        paragraph = table = 0
        for element in body:
            if element.tag == w("p"):
                units.append((f"p{paragraph}", normalize(text_of(element))))
                paragraph += 1
            elif element.tag == w("tbl"):
                for ri, row in enumerate(element.findall("w:tr", NS)):
                    for ci, cell in enumerate(row.findall("w:tc", NS)):
                        units.append((f"t{table}.r{ri}.c{ci}", normalize(text_of(cell))))
                table += 1
            elif element.tag != w("sectPr"):
                units.append((f"child{len(units)}", normalize(text_of(element))))
    return [(key, value) for key, value in units if value]


def without_references(units):
    start = next((i for i, (_, s) in enumerate(units) if REFERENCE_HEADING.fullmatch(s)), len(units))
    end = next((i for i in range(start + 1, len(units)) if POST_REFERENCE_HEADING.match(units[i][1])),
               len(units))
    return units[:start] + units[end:]


def report_body(report):
    if (report["engine"] != "pymupdf" or report["review_required"] or
            any(s["source"] == "compact_detail" for s in report["body_segments"])):
        return "", []
    values = []
    labels = []
    for run in report["body_runs"]:
        s = normalize(run["text"])
        values.append(s)
        labels.extend([run["kind"]] * len(s))
    return "".join(values), labels


def match_units(units, body):
    starts = {}
    offset = 0
    for i, (_, text) in enumerate(units):
        starts[offset] = i
        offset += len(text)
    starts[offset] = len(units)
    joined = "".join(text for _, text in units)
    start = joined.find(body)
    while start != -1:
        end = start + len(body)
        if start in starts and end in starts:
            yield units[starts[start]:starts[end]]
        start = joined.find(body, start + 1)


def label_counts(labels):
    return dict(sorted(Counter(labels).items()))


def bind_docx(path, body):
    if not path:
        return {"status": "not_supplied"}, []
    status = {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    if not body:
        return {**status, "status": "review_required"}, []
    units = docx_units(path)
    matches = {tuple(match) for source in (units, without_references(units))
               for match in match_units(source, body)}
    if len(matches) != 1:
        return {**status, "status": "ambiguous" if matches else "no_exact_body_match",
                "matched_characters": 0}, []
    match = next(iter(matches))
    return {**status, "status": "exact_report_body", "matched_characters": len(body),
            "matched_units": len(match)}, match


def unique_offset(body, text):
    start = body.find(text)
    return start if start != -1 and body.find(text, start + 1) == -1 else None


def compare_units(current_units, current_labels, previous_body, previous_labels, previous_units):
    old_counts = Counter(text for _, text in previous_units)
    new_counts = Counter(text for _, text in current_units)
    rows = []
    counter = Counter()
    offset = 0
    for key, text in current_units:
        new = label_counts(current_labels[offset:offset + len(text)])
        offset += len(text)
        # When a previous manuscript is matched, require a unique prior full unit.
        old_offset = unique_offset(previous_body, text) if new_counts[text] == 1 else None
        if previous_units and old_counts[text] != 1:
            old_offset = None
        if old_offset is None:
            if new.get("significant") or new.get("suspected"):
                rows.append({"unit": key, "anchor": text[:24], "current": new, "previous": None})
            continue
        old_slice = previous_labels[old_offset:old_offset + len(text)]
        new_slice = current_labels[offset - len(text):offset]
        old = label_counts(old_slice)
        counter.update(f"{p}->{q}" for p, q in zip(old_slice, new_slice))
        if any(label in old or label in new for label in ("significant", "suspected")):
            rows.append({"unit": key, "anchor": text[:24], "current": new, "previous": old})
    return rows, dict(sorted(counter.items()))


def metrics(report):
    return {"report_id": report["report_id"], "detect_time": report["detect_time"],
            "sha256": report["pdf_sha256"], "overall_ai_rate": report["overall_ai_rate"],
            "ai_chars": int(report["ai_chars"]) if report["ai_chars"] is not None else None,
            "total_chars": int(report["total_chars"]) if report["total_chars"] is not None else None,
            "suspected_chars": report["suspected_summary"]["reported_chars"],
            "warnings": [item["code"] for item in report["warnings"]]}


def metric_delta(previous, current):
    if any(s[k] is None for s in (previous, current)
           for k in ("overall_ai_rate", "ai_chars", "total_chars")):
        return None
    old_ai, old_total = previous["ai_chars"], previous["total_chars"]
    new_ai, new_total = current["ai_chars"], current["total_chars"]
    shown = Decimal(current["overall_ai_rate"].rstrip("%")) - Decimal(previous["overall_ai_rate"].rstrip("%"))
    result = {"displayed_percentage_point_change": float(shown),
              "ai_chars_change": new_ai - old_ai, "total_chars_change": new_total - old_total}
    if old_total > 0 and new_total > 0:
        old_ai_over_new_total = Decimal(old_ai) / Decimal(new_total)
        result["denominator_only_pp_at_old_ai_chars"] = round(float(
            (old_ai_over_new_total - Decimal(old_ai) / Decimal(old_total)) * 100), 2)
        result["ai_chars_pp_at_new_denominator"] = round(float(
            (Decimal(new_ai) / Decimal(new_total) - old_ai_over_new_total) * 100), 2)
    return result


def marked_blocks(body, labels):
    """Summarize contiguous marked text using the report's nonspace offsets."""
    blocks = []
    start = 0
    for label, group in groupby(labels):
        end = start + sum(1 for _ in group)
        if label in {"significant", "suspected"}:
            blocks.append({"kind": label, "start_offset": start, "local_nonspace_chars": end - start,
                           "start_anchor": body[start:min(start + 24, end)],
                           "end_anchor": body[max(start, end - 24):end]})
        start = end
    return blocks


def anchored_marks(body, labels, start, end):
    if not body:
        return {"status": "review_required"}
    first = unique_offset(body, normalize(start))
    last = unique_offset(body, normalize(end))
    if first is None or last is None or first + len(normalize(start)) > last:
        return {"status": "anchors_missing_ambiguous_or_out_of_order"}
    return {"status": "exact_anchors", "local_nonspace_chars": last - first,
            "local_marks": label_counts(labels[first:last])}


def compare_scope(scope, old_body, old_labels, new_body, new_labels):
    name, start, end = scope
    old = anchored_marks(old_body, old_labels, start, end)
    new = anchored_marks(new_body, new_labels, start, end)
    values = {"name": name, "previous": old, "current": new, "basis": "report_body_local_nonspace"}
    if old["status"] == new["status"] == "exact_anchors":
        values["local_significant_change"] = (new["local_marks"].get("significant", 0)
                                             - old["local_marks"].get("significant", 0))
    return values


def percentage(value):
    try:
        target = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("expected a percentage between 0 and 100") from None
    if not target.is_finite() or not 0 <= target <= 100:
        raise argparse.ArgumentTypeError("expected a percentage between 0 and 100")
    return target


def target_gap(current, target):
    total, marked = current["total_chars"], current["ai_chars"]
    if not total or marked is None:
        return None
    cap = int(Decimal(total) * target / 100)
    return {"target_percent_inclusive": float(target), "reported_denominator_assumed_fixed": total,
            "maximum_significant_chars": cap, "required_net_reduction_of_significant_chars": max(0, marked - cap),
            "basis": "arithmetic_scenario_at_current_denominator_not_a_retest_or_forecast"}


def compare(previous_pdf, current_pdf, previous_docx=None, current_docx=None, *,
            scopes=(), target_percent=None):
    previous, current = [extract_report(path, include_body_runs=True) for path in (previous_pdf, current_pdf)]
    old_body, old_labels = report_body(previous)
    new_body, new_labels = report_body(current)
    old_binding, old_units = bind_docx(previous_docx, old_body)
    new_binding, new_units = bind_docx(current_docx, new_body)
    checks, counts = (compare_units(new_units, new_labels, old_body, old_labels, old_units)
                      if old_body and new_units else ([], {}))
    old_metrics, new_metrics = metrics(previous), metrics(current)
    return {
        "previous": {**old_metrics, "docx_binding": old_binding},
        "current": {**new_metrics, "docx_binding": new_binding},
        "report_relation": ("identical_pdf" if old_metrics["sha256"] == new_metrics["sha256"]
                            else "distinct_pdf"),
        "reported_delta": metric_delta(old_metrics, new_metrics),
        "current_marked_blocks": marked_blocks(new_body, new_labels) if new_body else None,
        "unchanged_text_mark_transitions": counts,
        "units_touching_marks": checks,
        **({"report_scopes": [compare_scope(scope, old_body, old_labels, new_body, new_labels)
                             for scope in scopes]} if scopes else {}),
        **({"target_gap": target_gap(new_metrics, target_percent)} if target_percent is not None else {}),
        "transition_scope": ("exact_current_and_previous_units" if old_units else "current_units_in_previous_report_body")
        if old_body and new_units else "unavailable",
        "note": "标记迁移仅统计两篇报告中唯一匹配的原样文字，取本地非空白字符。缺少旧对照不等于新写，迁移计数不与知网分子做加减。"
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_pdf", type=Path)
    parser.add_argument("current_pdf", type=Path)
    parser.add_argument("--previous-docx", type=Path)
    parser.add_argument("--current-docx", type=Path)
    parser.add_argument("--scope", nargs=3, metavar=("NAME", "START", "END"), action="append", default=[],
                        help="Count marks between two unique report body anchors, including START and excluding END.")
    parser.add_argument("--target-percent", type=percentage,
                        help="Show arithmetic gap at the current report denominator, without predicting a retest.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = compare(args.previous_pdf, args.current_pdf, args.previous_docx, args.current_docx,
                     scopes=args.scope, target_percent=args.target_percent)
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    if any(pair["docx_binding"]["status"] not in {"not_supplied", "exact_report_body"}
           for pair in (result["previous"], result["current"])):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
