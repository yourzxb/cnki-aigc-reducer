# cnki-aigc-reducer

用于核对知网 AIGC 报告与实际送检稿、比较复检结果，并辅助修订中文学术稿件的 Codex 技能。支持定位连续标记、核对报告是否重复、逐项保留研究数据和引文，并记录含空格字符数及版式检查结果。修订后的检测结果以对应文件的复检报告为准。

## 安装

将此仓库克隆到 `~/.codex/skills/cnki-aigc-reducer`，然后在 Codex 中调用 `$cnki-aigc-reducer`。

## 命令行

使用 Python 3.10+。解析和逐段对照 PDF 建议安装 PyMuPDF。

```sh
python -m pip install pymupdf
python scripts/extract_cnki_aigc_report.py report.pdf --markdown
python scripts/inspect_docx.py manuscript.docx
python scripts/compare_retests.py previous.pdf current.pdf --previous-docx previous.docx --current-docx current.docx
python -m unittest discover -s scripts
```

使用流程见 [SKILL.md](SKILL.md)。本项目采用 [MIT 许可证](LICENSE)。
