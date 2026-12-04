"""Compile the finished chapters of the current book into a .docx file."""

import re
from io import BytesIO

from config import language_info
from parsers import clean_chapter_text
from project import paths
from storage import book_language, get_chapters, read_text


def collect_chapters() -> list:
    """All chapters with content, in order; the reviewed ("_editor") version is
    preferred over the draft. Returns dicts with number, title, content, reviewed."""
    p = paths()
    collected = []
    for chapter in sorted(get_chapters(), key=lambda c: c.get("chapter_number", 0)):
        number = chapter.get("chapter_number")
        content = read_text(p.chapter_file(number, "editor"))
        reviewed = bool(content)
        if not content:
            content = read_text(p.chapter_file(number))
        if not content:
            continue
        collected.append({
            "number": number,
            "title": chapter.get("title", ""),
            "content": clean_chapter_text(content),
            "reviewed": reviewed,
        })
    return collected


def _set_document_language(doc, locale_code: str):
    """Set the proofing language (w:lang) on the document defaults and main styles,
    so Word spell-checks the book in its own language."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def apply(rpr):
        lang = rpr.find(qn("w:lang"))
        if lang is None:
            lang = OxmlElement("w:lang")
            rpr.append(lang)
        lang.set(qn("w:val"), locale_code)
        lang.set(qn("w:eastAsia"), locale_code)
        lang.set(qn("w:bidi"), locale_code)

    styles_el = doc.styles.element
    rpr_default = styles_el.find(qn("w:docDefaults") + "/" + qn("w:rPrDefault") + "/" + qn("w:rPr"))
    if rpr_default is not None:
        apply(rpr_default)
    for style_name in ("Normal", "Title", "Subtitle", "Heading 1"):
        try:
            apply(doc.styles[style_name].element.get_or_add_rPr())
        except KeyError:
            continue


def build_book_docx(project_name: str, language: str = None) -> bytes:
    """Build a formatted .docx book and return its bytes."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    language = language or book_language()
    info = language_info(language)
    chapter_word = info["chapter"]

    collected = collect_chapters()
    doc = Document()

    normal = doc.styles["Normal"]
    normal.font.name = "Georgia"
    normal.font.size = Pt(11)
    if info.get("code"):
        _set_document_language(doc, info["code"])

    title_text = project_name.replace("_", " ").replace("-", " ").title()
    doc.add_heading(title_text, level=0).alignment = WD_ALIGN_PARAGRAPH.CENTER

    subtitle = doc.add_paragraph(f"A novel in {len(collected)} chapters")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.style = doc.styles["Subtitle"]
    doc.add_page_break()

    for index, chapter in enumerate(collected):
        heading = doc.add_heading(f"{chapter_word} {chapter['number']}: {chapter['title']}", level=1)
        heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
        for block in re.split(r"\n\s*\n", chapter["content"]):
            block = re.sub(r"\s*\n\s*", " ", block).strip()
            if block:
                doc.add_paragraph(block)
        if index < len(collected) - 1:
            doc.add_page_break()

    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
