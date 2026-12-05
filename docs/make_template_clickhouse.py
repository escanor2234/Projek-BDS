"""Template 1 slide: Desain Skema ClickHouse (teks kanan kosong, siap diisi).

Output: docs/Template-Slide-ClickHouse.pptx
"""

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR
from pptx.util import Inches, Pt

BG = RGBColor(0x2E, 0x33, 0x20)
PANEL = RGBColor(0x1A, 0x1D, 0x13)
CARD = RGBColor(0x23, 0x28, 0x19)
CARD_HEAD = RGBColor(0x35, 0x3D, 0x24)
BORDER = RGBColor(0x45, 0x50, 0x2E)
CREAM = RGBColor(0xF2, 0xEF, 0xE2)
DIM = RGBColor(0xAF, 0xB6, 0x94)
ACCENT = RGBColor(0xC9, 0xD6, 0x9A)

TITLE_FONT = "Arial Black"
BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"


def rect(slide, x, y, w, h, fill, line=None, rounded=False):
    shp = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h),
    )
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(0.75)
    shp.shadow.inherit = False
    if rounded:
        shp.adjustments[0] = 0.04
    return shp


def textbox(slide, x, y, w, h):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return tf


def style(run, text, size, color, bold=False, font=BODY_FONT):
    run.text = text
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.name = font


def card(slide, x, y, w, h, title, rows, title_size=8.2, row_size=8.4):
    rect(slide, x, y, w, h, CARD, BORDER, rounded=True)
    rect(slide, x + 0.02, y + 0.02, w - 0.04, 0.22, CARD_HEAD, None, rounded=True)

    tf = textbox(slide, x + 0.09, y + 0.045, w - 0.16, 0.20)
    style(tf.paragraphs[0].add_run(), title, title_size, ACCENT, bold=True, font=MONO_FONT)

    split = x + 0.09 + (w - 0.2) * 0.56
    left = textbox(slide, x + 0.09, y + 0.29, (w - 0.2) * 0.57, h - 0.34)
    right = textbox(slide, split, y + 0.29, (w - 0.2) * 0.43, h - 0.34)

    first = True
    for name, ctype in rows:
        p = left.paragraphs[0] if first else left.add_paragraph()
        p.space_after = Pt(2.4)
        p.line_spacing = 0.95
        style(p.add_run(), name, row_size - 0.2, CREAM, font=MONO_FONT)

        q = right.paragraphs[0] if first else right.add_paragraph()
        q.space_after = Pt(2.4)
        q.line_spacing = 0.95
        style(q.add_run(), ctype, row_size - 1.0, DIM, font=MONO_FONT)
        first = False


def main():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    # Background
    rect(slide, 0, 0, 13.333, 7.5, BG)

    # ---------- Panel kiri ----------
    rect(slide, 0.34, 0.34, 4.72, 6.82, PANEL, BORDER, rounded=True)

    card(slide, 0.52, 0.52, 2.52, 2.62, "fact_occurrences", [
        ("gbif_id", "Int64"),
        ("event_date", "Date32"),
        ("event_year", "UInt16"),
        ("event_month", "UInt8"),
        ("kingdom", "LowCardinality"),
        ("species", "LowCardinality"),
        ("scientific_name", "String"),
        ("individual_count", "Int32"),
        ("decimal_latitude", "Float64"),
        ("decimal_longitude", "Float64"),
        ("record_version", "UInt32"),
    ])

    card(slide, 3.14, 0.52, 1.74, 1.02, "partitions", [
        ("2023", ""),
        ("2024", ""),
        ("2025", ""),
        ("default", ""),
    ], row_size=7.8)

    card(slide, 3.14, 1.66, 1.74, 0.88, "replicas", [
        ("clickhouse", ""),
        ("clickhouse-2", ""),
        ("keeper", ""),
    ], row_size=7.8)

    card(slide, 0.52, 3.26, 2.52, 0.98, "engine", [
        ("Replicated", "MergeTree"),
        ("record_version", "Replacing"),
        ("Keeper", "coord"),
    ], row_size=7.8)

    card(slide, 0.52, 4.36, 2.52, 0.98, "system.parts", [
        ("partition", ""),
        ("rows", ""),
        ("bytes_on_disk", ""),
    ], row_size=7.8)

    card(slide, 3.14, 2.66, 1.74, 1.48, "types", [
        ("Int64", "id"),
        ("UInt8/16", "kecil"),
        ("Date32", "tanggal"),
        ("Float64", "koordinat"),
        ("String", "teks"),
    ], row_size=7.5)

    card(slide, 3.14, 4.26, 1.74, 1.08, "cluster gbif", [
        ("1", "shard"),
        ("2", "replica"),
        ("1", "keeper"),
    ], row_size=7.8)

    # caption bawah panel
    tf = textbox(slide, 0.52, 5.62, 4.35, 1.20)
    p = tf.paragraphs[0]
    style(p.add_run(), "PARTITION BY event_year", 7.4, ACCENT, font=MONO_FONT)
    p2 = tf.add_paragraph()
    p2.space_before = Pt(4)
    style(p2.add_run(), "ORDER BY (kingdom, species, event_year, gbif_id)", 7.4, DIM, font=MONO_FONT)
    p3 = tf.add_paragraph()
    p3.space_before = Pt(4)
    style(p3.add_run(), "ENGINE ReplicatedReplacingMergeTree", 7.4, DIM, font=MONO_FONT)
    p4 = tf.add_paragraph()
    p4.space_before = Pt(4)
    style(p4.add_run(), "900.000 baris  |  23,44 MB  |  2 node", 7.4, DIM, font=MONO_FONT)

    # ---------- Kanan: area teks (kosong) ----------
    rect(slide, 12.94, 0.55, 0.07, 1.15, ACCENT)

    # Judul
    tf = textbox(slide, 5.32, 0.42, 7.40, 1.45)
    p = tf.paragraphs[0]
    p.line_spacing = 0.92
    style(p.add_run(), "JUDUL SLIDE", 32, CREAM, bold=True, font=TITLE_FONT)
    p2 = tf.add_paragraph()
    p2.line_spacing = 0.92
    style(p2.add_run(), " ", 32, CREAM, bold=True, font=TITLE_FONT)

    # Bullet kosong (5 slot)
    tf = textbox(slide, 5.34, 1.98, 7.35, 3.30)
    first = True
    for _ in range(5):
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.space_after = Pt(14)
        p.line_spacing = 0.95
        style(p.add_run(), "•  ", 9.8, ACCENT, bold=True)
        style(p.add_run(), " ", 9.8, CREAM)

    # Bagian DATABASE
    tf = textbox(slide, 5.34, 5.32, 7.35, 0.24)
    style(tf.paragraphs[0].add_run(), "DATABASE", 9.6, CREAM, bold=True)

    tf = textbox(slide, 5.34, 5.64, 7.35, 1.55)
    db_rows = [
        ("1. ", False),
        ("2. ", False),
        ("a. ", True),
        ("b. ", True),
        ("c. ", True),
        ("3. ", False),
    ]
    first = True
    for label, is_sub in db_rows:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        if is_sub:
            p.space_after = Pt(2)
            style(p.add_run(), "     " + label, 8.2, DIM)
            style(p.add_run(), " ", 8.2, DIM)
        else:
            p.space_after = Pt(4)
            style(p.add_run(), label, 8.4, CREAM, bold=True)
            style(p.add_run(), " ", 8.4, CREAM)

    out = Path(__file__).resolve().parent / "Template-Slide-ClickHouse.pptx"
    prs.save(out)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
