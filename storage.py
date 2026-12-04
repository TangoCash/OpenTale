"""Reading and writing a book's files (world, characters, chapters, settings, ...)."""

import json
import math
import os

from config import default_language
from project import paths

PREVIOUS_CHAPTER_CONTEXT_LENGTH = 8000


def read_text(path: str, strip: bool = True) -> str:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        return content.strip() if strip else content
    return ""


def write_text(path: str, content: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content or "")


def write_json(path: str, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _has_content(path: str) -> bool:
    return os.path.exists(path) and os.path.getsize(path) > 0


def get_world_theme() -> str:
    return read_text(paths().world_file)


def get_characters() -> str:
    return read_text(paths().characters_file)


def get_outline() -> str:
    return read_text(paths().outline_file)


def get_synopsis() -> str:
    return read_text(paths().synopsis_file)


def get_master_prompt() -> str:
    return read_text(paths().master_prompt_file)


def get_action_beats(chapter_number: int) -> str:
    return read_text(paths().chapter_file(chapter_number, "action_beats"))


def get_chapters() -> list:
    """Chapter index from chapters.json, with flags for existing content."""
    p = paths()
    chapters = []
    if os.path.exists(p.chapters_json_file):
        with open(p.chapters_json_file, "r", encoding="utf-8") as f:
            try:
                chapters = json.load(f)
            except json.JSONDecodeError:
                chapters = []

    for chapter in chapters:
        n = chapter["chapter_number"]
        chapter["has_content"] = _has_content(p.chapter_file(n))
        chapter["has_been_reviewed"] = _has_content(p.chapter_file(n, "editor"))
        chapter["has_action_beats"] = _has_content(p.chapter_file(n, "action_beats"))
    return chapters


def save_chapters_index(chapters: list):
    write_json(paths().chapters_json_file, chapters)


def find_chapter(chapters: list, chapter_number: int):
    return next((ch for ch in chapters if ch["chapter_number"] == chapter_number), None)


def get_paginated_chapters(page: int, per_page: int) -> dict:
    all_chapters = get_chapters()
    total = len(all_chapters)
    total_pages = math.ceil(total / per_page) if per_page > 0 else 1
    start = (page - 1) * per_page
    return {
        "chapters": all_chapters[start:start + per_page],
        "total_pages": total_pages,
        "current_page": page,
        "total_chapters": total,
        "per_page": per_page,
    }


def get_paginated_chapters_from_request(request, chapters, chapter_number):
    per_page = request.args.get("per_page", 10, type=int)
    if "page" in request.args:
        page = request.args.get("page", 1, type=int)
    else:
        try:
            index = [c["chapter_number"] for c in chapters].index(chapter_number)
            page = math.ceil((index + 1) / per_page)
        except (ValueError, ZeroDivisionError):
            page = 1
    return get_paginated_chapters(page, per_page)


def get_settings() -> dict:
    p = paths()
    if os.path.exists(p.settings_file):
        with open(p.settings_file, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}
    return {}


def save_settings(settings: dict):
    write_json(paths().settings_file, settings)


def update_chapter_settings(chapter_number: int, **values):
    """Store per-chapter style settings (point_of_view, tense, min_words); None is skipped."""
    settings = get_settings()
    chapter_settings = settings.setdefault("chapters", {}).setdefault(str(chapter_number), {})
    for key, value in values.items():
        if value is not None:
            chapter_settings[key] = value
    save_settings(settings)


def get_chapter_settings(chapter_number: int) -> dict:
    s = get_settings().get("chapters", {}).get(str(chapter_number), {})
    return {
        "point_of_view": s.get("point_of_view", "Third-person limited"),
        "tense": s.get("tense", "Past tense"),
        "min_words": s.get("min_words", "5000"),
    }


def book_language() -> str:
    """The current book's language; falls back to the default from config.json."""
    return (get_settings().get("language") or "").strip() or default_language()


def get_previous_chapter_context(chapter_number: int) -> str:
    """The end of the previous chapter (reviewed version preferred), for continuity."""
    if chapter_number <= 1:
        return ""
    p = paths()
    editor_path = p.chapter_file(chapter_number - 1, "editor")
    draft_path = p.chapter_file(chapter_number - 1)
    path = editor_path if _has_content(editor_path) else draft_path
    content = read_text(path, strip=False)
    return content[-PREVIOUS_CHAPTER_CONTEXT_LENGTH:]


def book_version_path(chapter_number: int) -> str:
    """The file that goes into the book: the reviewed version if it has content, else the draft.
    The continuity checker reads this file and fixes are applied to it."""
    p = paths()
    editor = p.chapter_file(chapter_number, "editor")
    return editor if _has_content(editor) else p.chapter_file(chapter_number)


def chapter_book_text(chapter_number: int) -> str:
    return read_text(book_version_path(chapter_number), strip=False)


def manuscript_text(chapters: list, only: list = None) -> str:
    """Chapters (book version) joined for the continuity agents; `only` limits the numbers."""
    parts = []
    for ch in chapters:
        if only is not None and ch["chapter_number"] not in only:
            continue
        content = chapter_book_text(ch["chapter_number"]).strip()
        if content:
            parts.append(f"--- Chapter {ch['chapter_number']}: {ch['title']} ---\n{content}")
    return "\n\n".join(parts)
