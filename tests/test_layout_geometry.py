import math

import fitz
import pytest
from PIL import Image, ImageDraw

from redos_pdf_combiner.layout_docx import (
    _contains_colored_ink, exclude_colored_ink_words, sanitize_layout_pages,
)
from redos_pdf_combiner.ocr import IndexedWord, PageText


def test_docx_layout_rotates_page_words_and_table_raster_together(tmp_path):
    from io import BytesIO
    from redos_pdf_combiner.layout_docx import orient_layout_pages, render_table_detection_images

    source = tmp_path / "sideways.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=100, height=160)
        page.draw_rect((10, 20, 30, 50), color=None, fill=(0, 0, 0))
        pdf.save(source)
    word = IndexedWord((10, 20, 30, 50), "Heading", 0, 0, 0)
    upright, = orient_layout_pages([PageText(0, 100, 160, (word,), True, 90)])
    assert (upright.width, upright.height) == (160, 100)
    assert upright.words[0].rect == (110, 10, 140, 30)
    image_data, = render_table_detection_images(source, [upright], dpi=72)
    with Image.open(BytesIO(image_data)) as image:
        assert image.size == (160, 100)
        assert image.getpixel((120, 20)) < 20
        assert image.getpixel((20, 35)) > 230


@pytest.mark.parametrize("rect", [
    (101, 10, 120, 30), (10, 101, 30, 120), (-30, 10, -10, 30),
    (10, -30, 30, -10), (40, 10, 20, 30), (10, 20, 30, 20),
    (math.nan, 10, 30, 40), (10, 10, math.inf, 30),
])
def test_color_filter_rejects_invalid_or_off_page_rectangles(rect):
    with Image.new("RGB", (100, 100), "blue") as image:
        assert not _contains_colored_ink(image, rect, 1)


def test_color_filter_clips_partially_visible_word():
    with Image.new("RGB", (100, 100), "blue") as image:
        assert _contains_colored_ink(image, (90, 90, 120, 120), 1)


def test_color_filter_retains_dark_text_with_color_fringes():
    with Image.new("RGB", (100, 40), (231, 249, 245)) as image:
        draw = ImageDraw.Draw(image)
        for x in range(12, 68, 8):
            draw.rectangle((x, 10, x + 4, 26), fill=(44, 121, 142))
            draw.rectangle((x, 10, x + 3, 26), fill=(22, 40, 41))
        assert not _contains_colored_ink(image, (10, 8, 70, 28), 1)


def test_color_filter_does_not_destroy_dense_tinted_page(tmp_path):
    from zipfile import ZipFile
    from redos_pdf_combiner.layout_ocr import source_to_layout_ocr_docx

    source, output = tmp_path / "scan.pdf", tmp_path / "result.docx"
    words = tuple(
        IndexedWord((15 + 36 * col, 20 + 24 * row, 44 + 36 * col, 31 + 24 * row),
                    "Scan%d%d" % (row, col), 0, row, col)
        for row in range(4) for col in range(4)
    )
    with fitz.open() as pdf:
        page = pdf.new_page(width=180, height=130)
        for word in words:
            page.draw_rect(word.rect, color=None, fill=(0.09, 0.32, 0.55))
        pdf.save(source)
    index = [PageText(0, 180, 130, words, True)]
    assert exclude_colored_ink_words(source, index) == index
    source_to_layout_ocr_docx(source, output, text_index=index, language="eng", detect_tables=False)
    with ZipFile(output) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert all(word.text in xml for word in words)


def test_color_filter_removes_isolated_stamp_but_leaves_native_text(tmp_path):
    source = tmp_path / "mixed.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=160, height=140)
        page.draw_rect((10, 10, 50, 24), fill=(0.1, 0.1, 0.7), color=None)
        page.draw_rect((10, 40, 50, 54), fill=(0.1, 0.1, 0.1), color=None)
        pdf.save(source)
    stamp = IndexedWord((10, 10, 50, 24), "Stamp", 0, 0, 0)
    text = IndexedWord((10, 40, 50, 54), "Text", 1, 0, 0)
    assert exclude_colored_ink_words(source, [PageText(0, 160, 140, (stamp, text), True)])[0].words == (text,)
    assert exclude_colored_ink_words(source, [PageText(0, 160, 140, (stamp, text), False)])[0].words == (stamp, text)


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_color_filter_uses_actual_page_index_and_display_coordinates(tmp_path, rotation):
    source = tmp_path / "pages.pdf"
    with fitz.open() as pdf:
        pdf.new_page(width=100, height=160)
        page = pdf.new_page(width=100, height=160)
        page.draw_rect(page.rect, fill=(0, 0, 1), color=None)
        page.set_rotation(rotation)
        width, height = page.rect.width, page.rect.height
        pdf.save(source)
    word = IndexedWord((10, 10, 30, 30), "Text", 0, 0, 0)
    result = exclude_colored_ink_words(source, [PageText(1, width, height, (word,), True)])
    assert result[0].page_index == 1
    assert not result[0].words


def test_sanitize_drops_bad_geometry_and_clips_visible_words():
    rects = [(101, 10, 120, 30), (math.nan, 10, 30, 40), (90, 10, 120, 30)]
    words = tuple(IndexedWord(rect, "Text", 0, 0, i) for i, rect in enumerate(rects))
    result = sanitize_layout_pages([PageText(0, 100, 100, words, False)], "eng")
    assert len(result[0].words) == 1
    assert result[0].words[0].rect == (90, 10, 100, 30)


def test_docx_conversion_completes_with_off_page_ocr_words(tmp_path):
    from zipfile import ZipFile
    from redos_pdf_combiner.layout_ocr import source_to_layout_ocr_docx

    source, output = tmp_path / "source.pdf", tmp_path / "result.docx"
    with fitz.open() as pdf:
        page = pdf.new_page(width=200, height=300)
        page.insert_text((20, 40), "Example")
        pdf.save(source)
    words = (
        IndexedWord((20, 25, 80, 42), "Example", 0, 0, 0),
        IndexedWord((300, 25, 350, 42), "Outside", 0, 0, 1),
    )
    source_to_layout_ocr_docx(source, output,
        text_index=[PageText(0, 200, 300, words, True)], language="eng")
    with ZipFile(output) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "Example" in xml
    assert "Outside" not in xml
