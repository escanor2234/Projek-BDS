"""Generate 1-slide PPTX: Desain Skema ClickHouse (gaya referensi hijau-olive).

Output: docs/Slide-ClickHouse-Orang3.pptx
"""

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

BG = RGBColor(0x2E, 0x33, 0x20)
PANEL = RGBColor(0x1A, 0x1D, 0x13)
PANEL_BORDER = RGBColor(0x4A, 0x55, 0x33)
CREAM = RGBColor(0xF2, 0xEF, 0xE2)
DIM = RGBColor(0xAF, 0xB6, 0x94)
ACCENT = RGBColor(0xC9, 0xD6, 0x9A)
MUTED_BG = RGBColor(0x23, 0x28, 0x19)

TITLE_FONT = "Arial Black"
BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"

COLUMNS = [
    ("gbif_id", "Int64", True),
    ("event_date", "Date32", False),
    ("event_year", "UInt16", True),
    ("event_month", "UInt8", False),
    ("kingdom", "LowCardinality(String)", False),
    ("phylum", "LowCardinality(String)", False),
    ("class_name", "LowCardinality(String)", False),
    ("order_name", "LowCardinality(String)", False),
    ("family", "LowCardinality(String)", False),
    ("genus", "LowCardinality(String)", False),
    ("species", "LowCardinality(String)", False),
    ("scientific_name", "String", False),
    ("state_province", "LowCardinality(String)", False),
    ("basis_of_record", "LowCardinality(String)", False),
    ("occurrence_status", "LowCardinality(String)", False),
    ("individual_count", "Int32", False),
    ("decimal_latitude", "Float64", False),
    ("decimal_longitude", "Float64", False),
    ("record_version", "UInt32 DEFAULT 1", False),
]

BULLETS = [
    ("Columnar OLAP: ",
     "data disimpan per kolom, bukan per baris. Agregasi hanya membaca kolom yang "
     "dipakai, dan kompresi mencapai 3,3x (76,78 MB menjadi 23,44 MB pada 900K)."),
    ("Denormalisasi (tanpa JOIN): ",
     "taksonomi digandakan di fact table supaya query analitik tidak perlu join "
     "seperti skema 3NF PostgreSQL."),
    ("Partisi Tahunan (PARTITION BY event_year): ",
     "tiap tahun menjadi partisi fisik terpisah, sehingga filter waktu hanya membaca "
     "partisi yang diminta (partition pruning)."),
    ("Sort Key + Primary Index: ",
     "ORDER BY (kingdom, species, event_year, gbif_id) membuat filter taksonomi dan "
     "tahun bisa melewati granula, sekaligus menjadikan gbif_id kunci dedup."),
    ("LowCardinality & tipe minimal: ",
     "kolom kategori disimpan sebagai dictionary (UInt8 / UInt16 / Int32, Date32) "
     "agar hemat disk dan RAM."),
    ("ReplicatedReplacingMergeTree: ",
     "dua replika lewat ClickHouse Keeper, plus update idempoten berdasarkan "
     "record_version."),
]

DB_ITEMS = [
    ("1. ", "Database biotrack", " - dibuat ON CLUSTER gbif (1 shard, 2 replika, 1 Keeper)."),
    ("2. ", "Tabel fact_occurrences", " (Fact Table Observasi)"),
]

DB_SUB = [
    ("a. ", "Identitas & waktu: ", "gbif_id, event_date, event_year, event_month"),
    ("b. ", "Taksonomi: ", "kingdom, phylum, class_name, order_name, family, genus, species, scientific_name"),
    ("c. ", "Lokasi & status: ", "state_province, basis_of_record, occurrence_status, individual_count, latitude, longitude"),
]


def add_rect(slide, x, y, w, h, fill, line=None, rounded=False):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h),
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = Pt(1)
    shape.shadow.inherit = False
    if rounded:
        shape.adjustments[0] = 0.03
    return shape


def txbox(slide, x, y, w, h):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return tf


def set_run(run, text, size, color, bold=False, font=BODY_FONT, italic=False):
    run.text = text
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font


def main():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    # Background
    add_rect(slide, 0, 0, 13.333, 7.5, BG)

    # ---------- Panel skema (kiri) ----------
    add_rect(slide, 0.42, 0.38, 4.55, 6.74, PANEL, PANEL_BORDER, rounded=True)

    tf = txbox(slide, 0.68, 0.58, 4.05, 0.36)
    set_run(tf.paragraphs[0].runs[0] if tf.paragraphs[0].runs else tf.paragraphs[0].add_run(),
            "biotrack.fact_occurrences", 13, CREAM, bold=True, font=BODY_FONT)

    tf = txbox(slide, 0.68, 0.94, 4.05, 0.26)
    set_run(tf.paragraphs[0].add_run(), "ReplicatedReplacingMergeTree", 8.5, ACCENT, font=MONO_FONT)

    # garis pemisah
    add_rect(slide, 0.68, 1.24, 4.03, 0.012, RGBColor(0x4A, 0x55, 0x33))

    # kolom: nama & tipe
    tf_col = txbox(slide, 0.68, 1.36, 2.28, 4.55)
    tf_typ = txbox(slide, 2.92, 1.36, 1.80, 4.55)
    for i, (name, ctype, is_key) in enumerate(COLUMNS):
        p = tf_col.paragraphs[0] if i == 0 else tf_col.add_paragraph()
        p.space_after = Pt(1.2)
        p.line_spacing = 1.0
        set_run(p.add_run(), name, 8.6, ACCENT if is_key else CREAM,
                bold=is_key, font=MONO_FONT)

        q = tf_typ.paragraphs[0] if i == 0 else tf_typ.add_paragraph()
        q.space_after = Pt(1.2)
        q.line_spacing = 1.0
        set_run(q.add_run(), ctype, 8.6, DIM, font=MONO_FONT)

    # badge kunci
    badge = add_rect(slide, 0.68, 5.98, 2.55, 0.28, MUTED_BG, PANEL_BORDER, rounded=True)
    btf = badge.text_frame
    btf.margin_left = Inches(0.06)
    btf.margin_top = 0
    btf.margin_bottom = 0
    btf.vertical_anchor = MSO_ANCHOR.MIDDLE
    set_run(btf.paragraphs[0].add_run(),
            "partition key + sort key", 7.5, ACCENT, font=MONO_FONT)

    tf = txbox(slide, 0.68, 6.36, 4.05, 0.62)
    p = tf.paragraphs[0]
    set_run(p.add_run(), "PARTITION BY event_year", 7.6, DIM, font=MONO_FONT)
    p2 = tf.add_paragraph()
    set_run(p2.add_run(), "ORDER BY (kingdom, species, event_year, gbif_id)", 7.6, DIM, font=MONO_FONT)

    # ---------- Judul (kanan) ----------
    tf = txbox(slide, 5.28, 0.42, 7.55, 1.30)
    p = tf.paragraphs[0]
    p.line_spacing = 0.92
    set_run(p.add_run(), "DESAIN SKEMA", 30, CREAM, bold=True, font=TITLE_FONT)
    p2 = tf.add_paragraph()
    p2.line_spacing = 0.92
    set_run(p2.add_run(), "CLICKHOUSE", 30, CREAM, bold=True, font=TITLE_FONT)

    # ---------- Bullet ----------
    tf = txbox(slide, 5.30, 1.74, 7.55, 3.55)
    first = True
    for lead, rest in BULLETS:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.space_after = Pt(5)
        p.line_spacing = 0.94
        set_run(p.add_run(), "•  ", 9.4, ACCENT, bold=True)
        set_run(p.add_run(), lead, 9.4, CREAM, bold=True)
        set_run(p.add_run(), rest, 9.4, CREAM)

    # ---------- Bagian DATABASE ----------
    tf = txbox(slide, 5.30, 5.30, 7.55, 0.24)
    set_run(tf.paragraphs[0].add_run(), "DATABASE", 9.6, CREAM, bold=True)

    tf = txbox(slide, 5.30, 5.60, 7.55, 1.55)
    first = True
    for num, name, rest in DB_ITEMS:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.space_after = Pt(1.5)
        p.line_spacing = 0.95
        set_run(p.add_run(), num, 8.4, CREAM, bold=True)
        set_run(p.add_run(), name, 8.4, CREAM, bold=True, font=BODY_FONT)
        set_run(p.add_run(), rest, 8.4, DIM)

    for num, lead, rest in DB_SUB:
        p = tf.add_paragraph()
        p.space_after = Pt(1.2)
        p.line_spacing = 0.95
        p.level = 1
        set_run(p.add_run(), num, 8.2, DIM)
        set_run(p.add_run(), lead, 8.2, DIM, bold=True)
        set_run(p.add_run(), rest, 8.2, DIM)

    p = tf.add_paragraph()
    p.space_before = Pt(2)
    p.line_spacing = 0.95
    set_run(p.add_run(), "3. ", 8.4, CREAM, bold=True)
    set_run(p.add_run(), "Tabel replication_demo", 8.4, CREAM, bold=True)
    set_run(p.add_run(), " - uji replikasi dua node lewat Keeper.", 8.4, DIM)

    # garis aksen kanan atas
    add_rect(slide, 12.92, 0.55, 0.06, 1.15, ACCENT)

    out = Path(__file__).resolve().parent / "Slide-ClickHouse-Orang3.pptx"
    prs.save(out)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
