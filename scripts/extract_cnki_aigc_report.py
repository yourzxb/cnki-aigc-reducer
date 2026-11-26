#!/usr/bin/env python3
"""Extract CNKI summary metrics and significant/suspected manuscript text.

Reported counts/shares come from the segment table, never regional percentages.
Observed text counts use Unicode non-whitespace characters and need not equal
CNKI's counting convention. Summary metadata is not an editing instruction.
PyMuPDF is preferred; pypdf is a lower-confidence, explicitly warned fallback.
"""
from __future__ import annotations

import argparse
import colorsys
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import re
from typing import Any


LABEL_KIND = {"显著": "significant", "疑似": "suspected"}
ROW = re.compile(r"(?P<ordinal>\d+)\s+片段\s*(?P<number>\d+)\s+"
                 r"(?P<chars>\d+)\s+(?P<label>显著|疑似)\s+(?P<rate>\d+(?:\.\d+)?%)")
COMPACT = re.compile(r"NO\.\s*(?P<ordinal>\d+)\s+片段\s*(?P<number>\d+)\s+"
                     r"字符数[:：]\s*(?P<chars>\d+)\s+AI特征[:：]\s*"
                     r"(?P<label>显著|疑似)\s+(?P<rate>\d+(?:\.\d+)?%)")
SIDE_NOTE = re.compile(r"^\s*\d+(?:\.\d+)?%\s*[（(]\s*\d+\s*[)）]\s*$")
FURNITURE = {"https://cx.cnki.net", "cx.cnki.net", "知网个人AIGC检测服务",
             "知网AIGC检测服务", "片段详情", "原文内容"}


def _count(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _warning(warnings, code, message, severity="review", **details):
    item = {"code": code, "severity": severity, "message": message, **details}
    if item not in warnings:
        warnings.append(item)


def _rgb(fill):
    if isinstance(fill, int):
        return tuple(((fill >> shift) & 255) / 255 for shift in (16, 8, 0))
    if isinstance(fill, (tuple, list)) and len(fill) == 3:
        return tuple(float(v) for v in fill)
    return None


def _classify_color(fill):
    """Known palettes plus conservative hue candidates; guesses require review."""
    rgb = _rgb(fill)
    if rgb is None:
        return "unknown", "unknown"
    r, g, b = rgb
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < .18 or v < .18:
        return "unmarked", "neutral"
    if s > .5 and v > .55 and (h < .055 or h > .96) and r > g * 1.6 and r > b * 1.5:
        known = [(1., 0., 0.), (230 / 255, 1 / 255, 17 / 255)]
        confidence = "known_palette" if min(max(abs(a-b) for a,b in zip(rgb,k)) for k in known) < .065 else "heuristic"
        return "significant", confidence
    if .06 <= h <= .17 and s > .35 and v > .3 and r > g > b:
        known = (217 / 255, 158 / 255, 76 / 255)
        confidence = "known_palette" if max(abs(a-b) for a,b in zip(rgb,known)) < .065 else "heuristic"
        return "suspected", confidence
    return "unknown", "unknown"


def _is_red(fill: Any) -> bool:
    """Legacy helper retained for callers; extraction now handles both kinds."""
    return _classify_color(fill)[0] == "significant"


def _is_furniture(text: str) -> bool:
    text = text.strip()
    return (not text or text in FURNITURE
            or bool(re.fullmatch(r"[—-]\s*\d+\s*[—-]", text))
            or bool(re.match(r"NO\s*[:：]\s*CNKI", text, re.I))
            or bool(re.match(r"检测时间\s*[:：]", text))
            or bool(SIDE_NOTE.fullmatch(text)))


def _clean_compact_segment_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if not _is_furniture(line)]
    # Report notes terminate the manuscript; author biographies remain content.
    result = []
    for line in lines:
        if re.fullmatch(r"说明\s*[:：]", line):
            break
        result.append(line)
    return "\n".join(result).strip()


def _extract_compact_segments(all_text: str) -> list[dict[str, Any]]:
    matches = list(COMPACT.finditer(all_text))
    result = []
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(all_text)
        result.append({"number": int(match["number"]), "chars": int(match["chars"]),
                       "label": match["label"], "rate": match["rate"],
                       "text": _clean_compact_segment_text(all_text[match.end():end])})
    return result


def _fitz_pages(path):
    import fitz
    pages = []
    with fitz.open(path) as doc:
        for pn, page in enumerate(doc, 1):
            lines = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    spans = [{"text": s["text"], "rgb": _rgb(s["color"]),
                              "bbox": list(s["bbox"])} for s in line["spans"]]
                    lines.append({"text": "".join(s["text"] for s in spans),
                                  "bbox": list(line["bbox"]), "spans": spans})
            lines.sort(key=lambda x: (round(x["bbox"][1], 1), x["bbox"][0]))
            pages.append({"page": pn, "text": page.get_text(), "lines": lines})
    return pages


def _pypdf_pages(path):
    from pypdf import PdfReader
    pages = []
    for pn, page in enumerate(PdfReader(str(path)).pages, 1):
        state = {"fill": (0., 0., 0.), "stack": []}
        lines = []

        def operand(op, args, cm, tm):
            if op == b"q": state["stack"].append(state["fill"])
            elif op == b"Q": state["fill"] = state["stack"].pop() if state["stack"] else (0., 0., 0.)
            elif op == b"rg": state["fill"] = tuple(float(x) for x in args[:3])
            elif op == b"g": state["fill"] = (float(args[0]),) * 3
            elif op == b"k":
                c,m,y,k = (float(x) for x in args[:4])
                state["fill"] = (1-min(1,c+k), 1-min(1,m+k), 1-min(1,y+k))

        def visitor(text, cm, tm, font, size):
            for part in text.splitlines():
                if part.strip():
                    lines.append({"text": part, "bbox": None, "spans": [
                        {"text": part, "rgb": state["fill"], "bbox": None}]})

        txt = page.extract_text(visitor_operand_before=operand, visitor_text=visitor) or ""
        pages.append({"page": pn, "text": txt, "lines": lines})
    return pages


def _segment_metadata(all_text, compact, warnings):
    region = None
    if "片段指标列表" in all_text:
        region = re.split(r"原文内容|片段详情|NO\.\s*\d+\s+片段",
                          all_text.split("片段指标列表", 1)[1], maxsplit=1)[0]
    matches = list(ROW.finditer(region or ""))
    segments = [{"number": int(m["number"]), "chars": int(m["chars"]),
                 "label": m["label"], "rate": m["rate"], "kind": LABEL_KIND[m["label"]],
                 "counted_in_displayed_rate": m["label"] == "显著", "source": "segment_table"}
                for m in matches]
    complete = bool(matches) and len(re.findall(r"片段\s*\d+", region or "")) == len(matches)
    if region is not None and not complete:
        _warning(warnings, "SEGMENT_TABLE_INCOMPLETE", "片段表未能完整解析；不得将缺失的疑似项视为零。")
    if not matches and compact:
        segments = [{**{k:v for k,v in c.items() if k != "text"},
                     "kind": LABEL_KIND[c["label"]], "counted_in_displayed_rate": c["label"] == "显著",
                     "source": "compact_detail"} for c in compact]
        complete = True
    if not segments:
        _warning(warnings, "SEGMENTS_UNKNOWN", "未取得可靠片段表或片段详情，显著/疑似数量均需人工核查。")
    return segments, complete


def _summary(segments, kind, complete, *, counting_verified=False):
    selected = [s for s in segments if s["kind"] == kind]
    share = sum((Decimal(s["rate"].rstrip("%")) for s in selected), Decimal(0))
    return {"status": "reported" if complete else "unknown", "source": "segments",
            "reported_chars": sum(s["chars"] for s in selected) if complete else None,
            "reported_rate": f"{share:.1f}%" if complete else None,
            "rate_basis": "sum_of_reported_segment_shares",
            "rate_note": "片段占比合计，可能有舍入差；不是重新测得的全文比例。",
            "segment_count": len(selected),
            "counted_in_displayed_rate": (kind == "significant") if counting_verified else None}


def extract_report(path: Path, *, engine: str = "auto", include_body_runs: bool = False) -> dict[str, Any]:
    path = Path(path)
    warnings = []
    if engine not in {"auto", "fitz", "pypdf"}:
        raise ValueError("engine must be auto, fitz, or pypdf")
    if engine != "pypdf":
        try:
            raw_pages = _fitz_pages(path)
            used_engine = "pymupdf"
        except ImportError:
            if engine == "fitz": raise
            raw_pages = _pypdf_pages(path)
            used_engine = "pypdf"
    else:
        raw_pages = _pypdf_pages(path)
        used_engine = "pypdf"
    if used_engine == "pypdf":
        _warning(warnings, "LOW_CONFIDENCE_FALLBACK", "使用pypdf回退：缺少可靠正文坐标，色彩及边注排除结果必须视觉核验。")
    all_text = "\n".join(p["text"] for p in raw_pages)
    compact = _extract_compact_segments(all_text)
    segments, complete = _segment_metadata(all_text, compact, warnings)
    rates = re.findall(r"AI特征值[:：]?\s*(\d+(?:\.\d+)?%)", all_text)
    # Only the global summary precedes the regional distribution. Keep regional
    # values in all_ai_rates_seen for compatibility, never substitute or sum them.
    summary_text = re.split(r"AIGC\s*片段分布图|片段指标列表", all_text, maxsplit=1)[0]
    summary_rates = re.findall(r"AI特征值[:：]?\s*(\d+(?:\.\d+)?%)", summary_text)
    ai_chars = re.findall(r"AI特征字符数[:：]?\s*(\d+)", summary_text)
    total_chars = re.findall(r"总字符数[:：]?\s*(\d+)", summary_text)
    if not summary_rates or not ai_chars or not total_chars:
        _warning(warnings, "GLOBAL_SUMMARY_INCOMPLETE", "全文汇总指标未完整取得；局部区间比例不会替代全文比例。")
    significant_chars = sum(s["chars"] for s in segments if s["kind"] == "significant")
    counting_verified = bool(complete and summary_rates and ai_chars and total_chars
                             and significant_chars == int(ai_chars[0]))
    if complete and ai_chars and significant_chars != int(ai_chars[0]):
        _warning(warnings, "SUMMARY_SEGMENT_MISMATCH",
                 "显著片段字符合计与全文AI特征字符数不一致；显著/疑似是否计入显示比例须人工核验。",
                 global_ai_chars=int(ai_chars[0]), significant_segment_chars=significant_chars)
    if not counting_verified:
        for segment in segments: segment["counted_in_displayed_rate"] = None
    report_id = re.search(r"NO\s*[:：]\s*([A-Z0-9_]+)", all_text)
    detect_time = re.search(r"检测时间[:：]\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", all_text)
    # Body markers, not a red percentage annotation, govern page-spanning scope.
    has_start = any(line["text"].strip() == "原文内容" for p in raw_pages for line in p["lines"])
    heuristic_start = not has_start and not compact
    if heuristic_start:
        _warning(warnings, "BODY_BOUNDARY_UNCERTAIN", "缺少“原文内容”标记；仅尝试摘要锚点，需视觉确认正文边界。")
    body_started = False
    body_finished = False
    inventory = {}
    pages = []
    body_segments = []
    body_runs = []
    active = None
    for page in raw_pages:
        collected = {"significant": [], "suspected": []}
        for li, line in enumerate(page["lines"]):
            txt = line["text"].strip()
            if txt == "原文内容": body_started = True
            if body_started and re.fullmatch(r"说明\s*[:：]", txt): body_finished = True
            if heuristic_start and not body_started and re.match(r"^(?:【摘要】|摘\s*要[:：])", txt):
                body_started = True
            in_body = body_started and not body_finished and not _is_furniture(txt)
            for span in line["spans"]:
                rgb = _rgb(span["rgb"])
                color = "unknown" if rgb is None else "#" + "".join(f"{max(0,min(255,round(v*255))):02x}" for v in rgb)
                kind, confidence = _classify_color(rgb)
                entry = inventory.setdefault(color, {"rgb": list(rgb) if rgb else None,
                    "classification": kind, "confidence": confidence, "chars": 0,
                    "body_chars": 0, "excluded_chars": 0, "pages": set()})
                n = _count(span["text"])
                entry["chars"] += n; entry["pages"].add(page["page"])
                usable = in_body and not _is_furniture(span["text"])
                entry["body_chars" if usable else "excluded_chars"] += n
                if not usable: continue
                if include_body_runs:
                    body_runs.append({"page": page["page"], "kind": kind, "text": span["text"]})
                if kind == "unknown" and n:
                    _warning(warnings, "UNKNOWN_BODY_COLOR", "正文存在未分类色彩；不可据此断言无疑似。", color=color)
                elif confidence == "heuristic" and n:
                    _warning(warnings, "HEURISTIC_BODY_COLOR", "正文色彩按色相推定类别，须与图例及原页核对。", color=color, kind=kind)
                if kind not in collected:
                    active = None
                    continue
                collected[kind].append(span["text"])
                marker = (page["page"], li)
                if active is None or active["kind"] != kind:
                    active = {"kind": kind, "label": "显著" if kind == "significant" else "疑似",
                              "source": "body_color", "pages": [], "colors": [], "text": "", "spans": []}
                    body_segments.append(active)
                if active["spans"] and active["spans"][-1]["line"] != list(marker): active["text"] += "\n"
                active["text"] += span["text"]
                if page["page"] not in active["pages"]: active["pages"].append(page["page"])
                if color not in active["colors"]: active["colors"].append(color)
                active["spans"].append({"page": page["page"], "line": list(marker),
                                        "bbox": span["bbox"], "text": span["text"], "color": color})
        red = collected["significant"]; suspected = collected["suspected"]
        pages.append({"page": page["page"], "chars": len(page["text"]),
                      "red_chars": len("".join(red)), "red_text": "\n".join(red).strip(), "red_runs": red,
                      "suspected_chars": len("".join(suspected)),
                      "suspected_text": "\n".join(suspected).strip(), "suspected_runs": suspected})
    for i, item in enumerate(body_segments, 1):
        item["id"] = i
        item["observed_nonspace_chars"] = _count(item["text"])
    # Gray compact detail blocks carry explicit labels; they do not need color.
    if compact and not body_segments:
        for i, segment in enumerate(compact, 1):
            body_segments.append({**segment, "id": i, "kind": LABEL_KIND[segment["label"]],
                                  "source": "compact_detail", "pages": [], "colors": [],
                                  "observed_nonspace_chars": _count(segment["text"])})
    summaries = {}
    for kind in LABEL_KIND.values():
        summary = _summary(segments, kind, complete, counting_verified=counting_verified)
        observed = sum(s["observed_nonspace_chars"] for s in body_segments if s["kind"] == kind)
        summary["observed_nonspace_chars"] = observed
        if (summary["reported_chars"] or 0) > 0 and not observed:
            _warning(warnings, "MARKED_BODY_MISSING", "片段报告非零但对应正文未提取；必须渲染核查，不能判为无标记。", kind=kind)
            summary["status"] = "body_missing"
        if complete and summary["reported_chars"] == 0 and observed:
            _warning(warnings, "SEGMENT_COLOR_CONFLICT", "片段表与正文颜色存在不一致，需核对格式与色彩。", kind=kind)
            summary["status"] = "inconsistent"
        if summary["reported_chars"] == 0 and any(w["code"] in {
                "UNKNOWN_BODY_COLOR", "BODY_BOUNDARY_UNCERTAIN", "LOW_CONFIDENCE_FALLBACK"} for w in warnings):
            summary["status"] = "uncertain"
        summaries[kind] = summary
    for item in inventory.values(): item["pages"] = sorted(item["pages"])
    return {"schema_version": 2, "path": str(path), "pdf_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "engine": used_engine, "report_id": report_id[1] if report_id else None,
            "detect_time": detect_time[1] if detect_time else None,
            "overall_ai_rate": summary_rates[0] if summary_rates else None, "all_ai_rates_seen": rates,
            "ai_chars": ai_chars[0] if ai_chars else None, "total_chars": total_chars[0] if total_chars else None,
            "segment_lines": [m[0].replace("\n", " ") for m in ROW.finditer(
                all_text.split("片段指标列表",1)[-1].split("原文内容",1)[0])],
            "compact_segments": compact, "segments": segments, "body_segments": body_segments,
            "significant_summary": summaries["significant"], "suspected_summary": summaries["suspected"],
            "counting_relation_verified": counting_verified,
            "count_note": "报告计数来自片段表；observed为本地Unicode非空白字符数，两者口径不同，不要求一致。reported_rate是已舍入片段占比的合计，可能有舍入差，不是新的全文AI率。",
            **({"body_runs": body_runs} if include_body_runs else {}),
            "color_inventory": inventory, "warnings": warnings,
            "review_required": any(w["severity"] == "review" for w in warnings), "pages": pages}


def print_markdown(report: dict[str, Any], file=None) -> None:
    out = file or __import__("sys").stdout
    def emit(value=""): print(value, file=out)
    emit(f"# CNKI AIGC Report: {Path(report['path']).name}\n")
    for key, label in [("report_id","Report ID"),("detect_time","Detection time"),
                       ("pdf_sha256","PDF SHA256"),("engine","Extraction engine"),
                       ("overall_ai_rate","Overall AI rate")]: emit(f"- {label}: {report.get(key)}")
    emit(f"- AI chars / total chars: {report.get('ai_chars')} / {report.get('total_chars')}")
    for kind in ["significant", "suspected"]:
        s = report[kind+"_summary"]
        emit(f"- {kind.title()} from segments: {s['reported_chars']} chars, {s['reported_rate']} (片段占比合计，可能有舍入差；{s['status']})")
    emit(f"- {report['count_note']}")
    emit("\n## Typed Segment Table")
    for s in report["segments"]: emit(f"- {s['number']}: {s['label']} / {s['chars']} chars / {s['rate']} / {s['source']}")
    if report["warnings"]:
        emit("\n## Warnings")
        for w in report["warnings"]: emit(f"- {w['code']}: {w['message']} {w.get('kind',w.get('color',''))}")
    if report["compact_segments"]:
        emit("\n## Compact Report Segments")
        for s in report["compact_segments"]:
            emit(f"\n### Segment {s['number']} ({s['label']}, {s['chars']} chars, {s['rate']})\n\n{s['text']}")
    for key, title in [("red_text", "Red Significant Manuscript Text By Page"),
                       ("suspected_text", "Suspected Manuscript Text By Page")]:
        emit(f"\n## {title}")
        for page in report["pages"]:
            if page[key]: emit(f"\n### Page {page['page']}\n\n{page[key]}")
    emit("\n## Color Inventory")
    for color, info in report["color_inventory"].items():
        emit(f"- {color}: {info['classification']} ({info['confidence']}), body {info['body_chars']}, excluded {info['excluded_chars']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--output", type=Path, help="write UTF-8 output instead of stdout")
    parser.add_argument("--strict", action="store_true", help="exit 2 if visual review warnings remain (output is still written)")
    parser.add_argument("--engine", choices=["auto", "fitz", "pypdf"], default="auto")
    args = parser.parse_args()
    report = extract_report(args.pdf, engine=args.engine)
    if args.markdown:
        buffer = io.StringIO(); print_markdown(report, buffer); result = buffer.getvalue()
    else: result = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output: args.output.write_text(result, encoding="utf-8")
    else: print(result, end="")
    if args.strict and report["review_required"]: raise SystemExit(2)


if __name__ == "__main__": main()
