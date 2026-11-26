#!/usr/bin/env python3
"""Read-only DOCX inventory and local Unicode counts; not a Word/CNKI estimator."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
MC = 'http://schemas.openxmlformats.org/markup-compatibility/2006'
EP = 'http://schemas.openxmlformats.org/officeDocument/2006/extended-properties'
NS = {'w': W}


def w(name: str) -> str:
    return f'{{{W}}}{name}'


def enabled(node: ET.Element | None) -> bool:
    return node is not None and node.get(w('val'), 'true').lower() not in {'0', 'false', 'off'}


def text_of(node: ET.Element) -> str:
    # Count final-text w:t nodes, excluding explicit deleted/moved-from/hidden runs.
    # AlternateContent chooses the first Choice as a local approximation; warn below.
    if node.tag in {w('del'), w('moveFrom')}:
        return ''
    if node.tag == w('r'):
        if enabled(node.find('w:rPr/w:vanish', NS)) or enabled(node.find('w:rPr/w:webHidden', NS)):
            return ''
    if node.tag == f'{{{MC}}}AlternateContent':
        child = node.find(f'{{{MC}}}Choice')
        if child is None:
            child = node.find(f'{{{MC}}}Fallback')
        return text_of(child) if child is not None else ''
    if node.tag == w('t'):
        return node.text or ''
    return ''.join(text_of(child) for child in node)


def counts(text: str) -> dict:
    return {'characters_including_spaces': len(text),
            'characters_excluding_whitespace': len(re.sub(r'\s', '', text))}


def unit(node: ET.Element, **identity) -> dict:
    text = text_of(node)
    return {**identity, 'text': text, 'text_sha256': hashlib.sha256(text.encode()).hexdigest(), **counts(text)}


def inspect_docx(path: Path) -> dict:
    path = Path(path)
    warnings = []
    with ZipFile(path) as archive:
        root = ET.fromstring(archive.read('word/document.xml'))
        body = root.find('w:body', NS)
        if body is None:
            raise ValueError('Missing word/document.xml body')
        paragraphs = [unit(p, paragraph_id=i) for i, p in enumerate(body.findall('w:p', NS))]
        tables = []
        for ti, table in enumerate(body.findall('w:tbl', NS)):
            cells = []
            rows = table.findall('w:tr', NS)
            for ri, row in enumerate(rows):
                for ci, cell in enumerate(row.findall('w:tc', NS)):
                    cells.append(unit(cell, table_id=ti, row_id=ri, cell_id=ci))
            tables.append({'table_id': ti, 'row_count': len(rows), 'cells': cells})
        main_text = text_of(body)
        stories = {}
        for name in archive.namelist():
            if re.fullmatch(r'word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml', name):
                stories[name] = counts(text_of(ET.fromstring(archive.read(name))))
        cached = {}
        if 'docProps/app.xml' in archive.namelist():
            app = ET.fromstring(archive.read('docProps/app.xml'))
            for key in ('Pages', 'Words', 'Characters', 'CharactersWithSpaces'):
                node = app.find(f'{{{EP}}}{key}')
                if node is not None:
                    cached[key] = node.text
        for tag, reason in [
            (w('del'), 'Tracked deletions excluded: confirm intended revision view.'),
            (w('ins'), 'Tracked insertions included: confirm intended revision view.'),
            (w('moveFrom'), 'Moved-from text excluded: confirm intended revision view.'),
            (w('vanish'), 'Explicit hidden runs excluded; inherited style hiding is not resolved.'),
            (w('webHidden'), 'Explicit web-hidden runs excluded; verify in the intended viewer.'),
            (w('txbxContent'), 'Text-box text is included; confirm the requested count scope.'),
            (w('instrText'), 'Field instructions are excluded; stored field results may be stale.'),
            (f'{{{MC}}}AlternateContent', 'AlternateContent approximated with its first Choice; verify rendering.'),
        ]:
            if any(True for _ in root.iter(tag)):
                warnings.append(reason)
        if any(s['characters_excluding_whitespace'] for s in stories.values()):
            warnings.append('Notes/headers/footers have text and are reported separately, not added to main_story.')
        media = {name: hashlib.sha256(archive.read(name)).hexdigest()
                 for name in archive.namelist() if name.startswith('word/media/')}
    return {
        'path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'count_method': 'Local Unicode code points in main-story w:t; includes references, captions and each physical table cell once; excludes whitespace for the second count. Not Word live statistics, CNKI characters, tokens or image OCR.',
        'main_story': counts(main_text), 'other_stories_not_in_main_count': stories,
        'cached_app_properties_not_authoritative': cached,
        'paragraphs': paragraphs, 'tables': tables, 'media_sha256': media, 'warnings': warnings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('docx', type=Path)
    parser.add_argument('--output', type=Path, help='Save JSON rather than print it')
    args = parser.parse_args()
    report = json.dumps(inspect_docx(args.docx), ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(report + '\n', encoding='utf-8')
    else:
        print(report)


if __name__ == '__main__':
    main()
