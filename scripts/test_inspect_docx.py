#!/usr/bin/env python3
"""Synthetic, privacy-free tests of count semantics and separate document stories."""
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from inspect_docx import inspect_docx


class CountTests(unittest.TestCase):
    def test_counts_physical_cells_and_final_text_without_metadata_cache(self):
        xml = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
          <w:p><w:r><w:t>甲 A </w:t></w:r><w:r><w:instrText>HIDDEN_FIELD_CODE</w:instrText></w:r></w:p>
          <w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>隐藏</w:t></w:r><w:del><w:r><w:delText>旧文</w:delText></w:r></w:del><w:ins><w:r><w:t>乙</w:t></w:r></w:ins></w:p>
          <w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>12 ms</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.docx'
            with ZipFile(path, 'w') as z:
                z.writestr('word/document.xml', xml)
                z.writestr('word/header1.xml', '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>页眉</w:t></w:r></w:p></w:hdr>')
                z.writestr('docProps/app.xml', '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Characters>9999</Characters></Properties>')
            report = inspect_docx(path)
        self.assertEqual(report['main_story']['characters_excluding_whitespace'], 7)
        self.assertEqual(report['main_story']['characters_including_spaces'], 10)
        self.assertEqual(len(report['tables'][0]['cells']), 1)
        self.assertEqual(report['other_stories_not_in_main_count']['word/header1.xml']['characters_excluding_whitespace'], 2)
        self.assertEqual(report['cached_app_properties_not_authoritative']['Characters'], '9999')
        self.assertGreaterEqual(len(report['warnings']), 4)


if __name__ == '__main__':
    unittest.main()
