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


def book_title(project_name: str) -> str:
    return project_name.replace("_", " ").replace("-", " ").title()


def _paragraphs(content: str) -> list:
    """Paragraphs of a chapter: blocks separated by blank lines, inner line breaks joined."""
    blocks = (re.sub(r"\s*\n\s*", " ", b).strip() for b in re.split(r"\n\s*\n", content))
    return [b for b in blocks if b]


def build_book_markdown(project_name: str, language: str = None) -> str:
    """The book as one Markdown file."""
    info = language_info(language or book_language())
    collected = collect_chapters()
    parts = [f"# {book_title(project_name)}", f"*{info['subtitle'].format(n=len(collected))}*"]
    for chapter in collected:
        parts.append(f"## {info['chapter']} {chapter['number']}: {chapter['title']}")
        parts.extend(_paragraphs(chapter["content"]))
    return "\n\n".join(parts) + "\n"


def _inline_html(text: str) -> str:
    """Escape a paragraph for XHTML and keep **bold** and *italic* from the model's markdown."""
    from html import escape

    text = escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", text)
    return text


_EPUB_CSS = """body { font-family: Georgia, serif; line-height: 1.5; margin: 0 5%; }
h1, h2 { text-align: center; font-weight: normal; }
h1 { margin-top: 30%; }
h2 { margin: 2em 0 1.5em; }
p { margin: 0; text-indent: 1.5em; text-align: justify; }
h2 + p, p.first { text-indent: 0; }
.subtitle { text-align: center; text-indent: 0; font-style: italic; margin-top: 1em; }
nav ol { list-style: none; padding: 0; }
"""


def _xhtml(lang: str, title: str, body: str, nav: bool = False) -> str:
    from html import escape

    ns_epub = ' xmlns:epub="http://www.idpf.org/2007/ops"' if nav else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml"{ns_epub} lang="{lang}" xml:lang="{lang}">\n'
        f'<head><meta charset="utf-8"/><title>{escape(title)}</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        f"<body>\n{body}\n</body>\n</html>\n"
    )


def build_book_epub(project_name: str, language: str = None) -> bytes:
    """The book as an EPUB 3 file (title page, table of contents, one file per chapter)."""
    import uuid
    import zipfile
    from datetime import datetime, timezone
    from html import escape

    info = language_info(language or book_language())
    lang = (info.get("code") or "en").split("-")[0]
    title = book_title(project_name)
    collected = collect_chapters()
    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'opentale:' + project_name)}"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    files = {}  # name -> (xhtml, heading)
    files["title.xhtml"] = (_xhtml(lang, title, (
        f"<h1>{escape(title)}</h1>\n"
        f'<p class="subtitle">{escape(info["subtitle"].format(n=len(collected)))}</p>'
    )), None)
    for chapter in collected:
        heading = f"{info['chapter']} {chapter['number']}: {chapter['title']}"
        paragraphs = "\n".join(f"<p>{_inline_html(p)}</p>" for p in _paragraphs(chapter["content"]))
        files[f"chapter_{chapter['number']}.xhtml"] = (
            _xhtml(lang, heading, f"<h2>{escape(heading)}</h2>\n{paragraphs}"), heading
        )

    toc = "\n".join(
        f'<li><a href="{name}">{escape(heading)}</a></li>' for name, (_, heading) in files.items() if heading
    )
    nav = _xhtml(lang, info["contents"], (
        f'<nav epub:type="toc" id="toc"><h2>{escape(info["contents"])}</h2>\n<ol>\n{toc}\n</ol></nav>'
    ), nav=True)

    manifest = "\n".join(
        f'<item id="f{i}" href="{name}" media-type="application/xhtml+xml"/>' for i, name in enumerate(files)
    )
    spine = "\n".join(f'<itemref idref="f{i}"/>' for i in range(len(files)))
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id" xml:lang="{lang}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="book-id">{book_id}</dc:identifier>
<dc:title>{escape(title)}</dc:title>
<dc:language>{lang}</dc:language>
<meta property="dcterms:modified">{modified}</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="css" href="style.css" media-type="text/css"/>
{manifest}
</manifest>
<spine>
{spine}
</spine>
</package>
"""
    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        # The mimetype entry must come first and be stored uncompressed.
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", _EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)
        for name, (xhtml, _) in files.items():
            z.writestr(f"OEBPS/{name}", xhtml, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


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

    title_text = book_title(project_name)
    doc.add_heading(title_text, level=0).alignment = WD_ALIGN_PARAGRAPH.CENTER

    subtitle = doc.add_paragraph(info["subtitle"].format(n=len(collected)))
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
