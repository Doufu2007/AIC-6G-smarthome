"""Build a cleanly formatted Word (.docx) technical proposal from the Markdown dossier.

Run from repository root:
    python -X utf8 -B docs/build_proposal_docx.py
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
SOURCE_MD = ROOT / 'docs' / '华为ICT创新赛_作品信息与技术方案书.md'
DEFAULT_OUT = ROOT / 'docs' / '华为ICT创新赛_作品技术方案书初稿.docx'
NAVY = RGBColor(0x10, 0x2A, 0x43)
TEAL = RGBColor(0x0F, 0x76, 0x6E)
INK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x52, 0x68, 0x7E)


def _set_run_font(run, *, name='Microsoft YaHei', size=10.5, bold=False, color=INK):
    run.font.name = name
    run._element.rPr.rFonts.set(qn('w:eastAsia'), name)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color


def _add_rich_runs(paragraph, text: str, *, size=10.5, base_color=INK):
    cleaned = re.sub(r'`([^`]+)`', r'\1', text)
    cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)
    parts = re.split(r'(\*\*[^*]+\*\*)', cleaned)
    for part in parts:
        if not part:
            continue
        if part.startswith('**') and part.endswith('**'):
            run = paragraph.add_run(part[2:-2])
            _set_run_font(run, size=size, bold=True, color=NAVY)
        else:
            run = paragraph.add_run(part)
            _set_run_font(run, size=size, bold=False, color=base_color)


def _shade_cell(cell, fill_hex: str):
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_table_borders(table):
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="94A3B8"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:left w:val="none"/><w:right w:val="none"/><w:insideV w:val="none"/>'
        '</w:tblBorders>'
    )
    tbl_pr.append(borders)


def _flush_table(doc: Document, rows: list[list[str]]):
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(table)
    width_fractions = {2: (0.24, 0.76), 3: (0.22, 0.23, 0.55)}.get(cols)
    if width_fractions:
        section = doc.sections[-1]
        content_width = section.page_width - section.left_margin - section.right_margin
        widths = [int(content_width * fraction) for fraction in width_fractions]
        table.autofit = False
        for column, width in zip(table.columns, widths):
            column.width = width
    for r_idx, row_cells in enumerate(rows):
        row = table.rows[r_idx]
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement('w:cantSplit'))
        if r_idx == 0:
            tr_pr.append(OxmlElement('w:tblHeader'))
        for c_idx in range(cols):
            cell = row.cells[c_idx]
            if width_fractions:
                cell.width = widths[c_idx]
            val = row_cells[c_idx] if c_idx < len(row_cells) else ''
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(3)
            if r_idx == 0:
                _shade_cell(cell, 'E6F5F3')
                run = p.add_run(re.sub(r'\*\*|`', '', val))
                _set_run_font(run, size=9.5, bold=True, color=NAVY)
            else:
                if r_idx % 2 == 0:
                    _shade_cell(cell, 'F8FAFC')
                _add_rich_runs(p, val, size=9.5, base_color=INK)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(2)
    spacer.paragraph_format.space_after = Pt(4)


def build_docx(source_md: Path = SOURCE_MD, output_path: Path = DEFAULT_OUT) -> Path:
    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.85)
        section.bottom_margin = Inches(0.85)
        section.left_margin = Inches(0.95)
        section.right_margin = Inches(0.95)

    lines = source_md.read_text(encoding='utf-8').splitlines()
    in_code = False
    table_buf: list[list[str]] = []

    def flush_pending_table():
        nonlocal table_buf
        if table_buf:
            _flush_table(doc, table_buf)
            table_buf = []

    for raw in lines:
        line = raw.rstrip()
        if line.strip().startswith('```'):
            flush_pending_table()
            in_code = not in_code
            if in_code:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(4)
                p.paragraph_format.space_after = Pt(4)
                run = p.add_run('【云边协同流程说明】Web 控制台（隐私本地旁路）→ 华为云 AgentArts 中央路由与 3 子智能体（RAG 知识库 + 远程只读 MCP POST /mcp，0 执行工具）→ SenseHome v11 边缘安全护栏校验与 30s 显式确认 → SQLite 幂等派发与独立读回。')
                _set_run_font(run, size=9.5, bold=False, color=TEAL)
            continue
        if in_code:
            continue

        stripped = line.strip()
        if not stripped or stripped == '---':
            flush_pending_table()
            continue

        if stripped.startswith('|') and stripped.endswith('|'):
            cells = [c.strip() for c in stripped.strip('|').split('|')]
            if all(re.fullmatch(r':?-+:?', c) for c in cells):
                continue
            table_buf.append(cells)
            continue

        flush_pending_table()

        if stripped.startswith('# '):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(6)
            heading = stripped[2:].strip().replace('）作品信息', '）\n作品信息', 1)
            run = p.add_run(heading)
            _set_run_font(run, size=18, bold=True, color=NAVY)
            sub = doc.add_paragraph()
            sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
            sub.paragraph_format.space_after = Pt(12)
            rsub = sub.add_run('SenseHome 智算家护协同体 · 华为云 AgentArts 赛题 2 初赛技术申报初稿')
            _set_run_font(rsub, size=10.5, bold=False, color=TEAL)
        elif stripped.startswith('## '):
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run(stripped[3:].strip())
            _set_run_font(run, size=13.5, bold=True, color=NAVY)
        elif stripped.startswith('### '):
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(7)
            p.paragraph_format.space_after = Pt(3)
            run = p.add_run(stripped[4:].strip())
            _set_run_font(run, size=11.5, bold=True, color=TEAL)
        elif stripped.startswith('> '):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.22)
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(6)
            _add_rich_runs(p, stripped[2:].strip(), size=9.5, base_color=MUTED)
        elif re.match(r'^(\d+\.|-)\s+', stripped):
            item_text = re.sub(r'^(\d+\.|-)\s+', '', stripped)
            prefix = '• ' if stripped.startswith('-') else stripped.split(' ', 1)[0] + ' '
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.22)
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(3)
            r0 = p.add_run(prefix)
            _set_run_font(r0, size=10.5, bold=True, color=TEAL)
            _add_rich_runs(p, item_text, size=10.5, base_color=INK)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = stripped.endswith('：')
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(4)
            _add_rich_runs(p, stripped, size=10.5, base_color=INK)

    flush_pending_table()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    print(f'Wrote {output_path}')
    return output_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Generate competition Word (.docx) proposal dossier')
    parser.add_argument('--source', type=Path, default=SOURCE_MD)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    build_docx(args.source, args.output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
