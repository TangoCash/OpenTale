"""Reading and writing a book's files (world, characters, chapters, settings, ...)."""

import json
import math
import os
import re
from datetime import datetime, timedelta

from config import default_language
from project import paths

PREVIOUS_CHAPTER_CONTEXT_LENGTH = 8000


def read_text(path: str, strip: bool = True) -> str:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        return content.strip() if strip else content
    return ""


HISTORY_KEEP = 20
_HISTORY_FILE_RE = re.compile(r"^chapter_(\d+)(_editor)?\.txt$")


def write_text(path: str, content: str):
    """Write a file. Chapter texts (draft and reviewed version) keep their previous
    content in chapters/history/ first, so every overwrite can be undone."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if _HISTORY_FILE_RE.match(os.path.basename(path)):
        _backup_version(path, content or "")
    with open(path, "w", encoding="utf-8") as f:
        f.write(content or "")


# ---------------------------------------------------------------- chapter history

def _history_dir(path: str) -> str:
    name = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(os.path.dirname(path), "history", name)


def _backup_version(path: str, new_content: str):
    """Store the current content of `path` before it is replaced (if it differs)."""
    if not os.path.exists(path):
        return
    old = read_text(path, strip=False)
    if not old.strip() or old == new_content:
        return
    folder = _history_dir(path)
    os.makedirs(folder, exist_ok=True)
    # Two saves within one clock tick get the same time; move on by a microsecond so
    # no version is overwritten (and the names still sort by time).
    when = datetime.now()
    newest = max((n[:-4] for n in os.listdir(folder) if n.endswith(".txt")), default="")
    while (stamp := when.strftime("%Y%m%d-%H%M%S-%f")) <= newest:
        when += timedelta(microseconds=1)
    with open(os.path.join(folder, f"{stamp}.txt"), "w", encoding="utf-8") as f:
        f.write(old)
    versions = sorted(os.listdir(folder))
    for name in versions[:-HISTORY_KEEP]:
        os.remove(os.path.join(folder, name))


def list_versions(chapter_number: int, kind: str = "") -> list:
    """Saved earlier versions of a chapter, newest first."""
    folder = _history_dir(paths().chapter_file(chapter_number, kind))
    if not os.path.isdir(folder):
        return []
    versions = []
    for name in sorted(os.listdir(folder), reverse=True):
        if not name.endswith(".txt"):
            continue
        text = read_text(os.path.join(folder, name), strip=False)
        stamp = datetime.strptime(name[:-4], "%Y%m%d-%H%M%S-%f")
        versions.append({
            "id": name[:-4],
            "time": stamp.strftime("%Y-%m-%d %H:%M:%S"),
            "words": count_words(text),
            "preview": " ".join(text.split())[:200],
        })
    return versions


def read_version(chapter_number: int, kind: str, version_id: str) -> str:
    if not re.fullmatch(r"\d{8}-\d{6}-\d{6}", version_id or ""):
        raise ValueError("Invalid version id")
    path = os.path.join(_history_dir(paths().chapter_file(chapter_number, kind)), f"{version_id}.txt")
    if not os.path.exists(path):
        raise FileNotFoundError(version_id)
    return read_text(path, strip=False)


def count_words(text: str) -> int:
    return len(re.findall(r"\w+(?:['’-]\w+)*", text or ""))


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

    chapter_settings = get_settings().get("chapters", {}) if chapters else {}
    for chapter in chapters:
        n = chapter["chapter_number"]
        chapter["has_content"] = _has_content(p.chapter_file(n))
        chapter["has_been_reviewed"] = _has_content(p.chapter_file(n, "editor"))
        chapter["has_action_beats"] = _has_content(p.chapter_file(n, "action_beats"))
        # Words of the version that goes into the book, against the chapter's minimum
        written = chapter["has_content"] or chapter["has_been_reviewed"]
        chapter["word_count"] = count_words(read_text(book_version_path(n))) if written else 0
        try:
            chapter["min_words"] = int(chapter_settings.get(str(n), {}).get("min_words") or DEFAULT_MIN_WORDS)
        except (TypeError, ValueError):
            chapter["min_words"] = int(DEFAULT_MIN_WORDS)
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


POINTS_OF_VIEW = ("First-person limited", "Second-person", "Third-person limited", "Third-person omniscient")
TENSES = ("Past tense", "Present tense")
DEFAULT_MIN_WORDS = "5000"


def get_book_style() -> dict:
    """Point of view and tense of the whole book (the "Language & narration" step).
    Books from before that step stored them per chapter: the first one found is used."""
    settings = get_settings()
    legacy = next((c for c in settings.get("chapters", {}).values() if c.get("point_of_view")), {})
    return {
        "point_of_view": settings.get("point_of_view") or legacy.get("point_of_view") or "Third-person limited",
        "tense": settings.get("tense") or legacy.get("tense") or "Past tense",
        "configured": bool(settings.get("point_of_view")),
    }


def get_chapter_settings(chapter_number: int) -> dict:
    """The style a chapter is written in: the book's POV and tense, the chapter's minimum words."""
    s = get_settings().get("chapters", {}).get(str(chapter_number), {})
    style = get_book_style()
    return {
        "point_of_view": style["point_of_view"],
        "tense": style["tense"],
        "min_words": s.get("min_words", DEFAULT_MIN_WORDS),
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


PLANNING_STEPS = ("synopsis", "world", "characters", "outline", "style")


def book_status() -> dict:
    """What is done in the current book, for the progress bar, the navigation and the home page."""
    p = paths()
    files = {
        "synopsis": p.synopsis_file,
        "world": p.world_file,
        "characters": p.characters_file,
        "outline": p.outline_file,
    }
    steps = {name: bool(read_text(path)) for name, path in files.items()}
    steps["style"] = get_book_style()["configured"]
    chapters = get_chapters()
    written = [c for c in chapters if c["has_content"] or c["has_been_reviewed"]]
    total = len(chapters)
    planned = sum(steps.values())
    chapter_share = len(written) / total if total else 0
    percent = round(100 * (planned + chapter_share) / (len(PLANNING_STEPS) + 1))

    next_step = next((s for s in PLANNING_STEPS if not steps[s]), None)
    next_chapter = next((c["chapter_number"] for c in chapters
                         if not (c["has_content"] or c["has_been_reviewed"])), None)
    if next_step:
        next_url = "/" + next_step
    elif next_chapter:
        next_url = f"/chapter/{next_chapter}"
    else:
        next_url = "/chapters" if total else "/outline"
    return {
        "steps": steps,
        "planned": planned,
        "planning_total": len(PLANNING_STEPS),
        "chapters_total": total,
        "chapters_written": len(written),
        "chapters_reviewed": sum(1 for c in chapters if c["has_been_reviewed"]),
        "words": sum(c["word_count"] for c in written),
        "target_words": sum(c["min_words"] for c in chapters),
        "percent": percent,
        "started": planned > 0,
        "next_step": next_step or ("chapter" if next_chapter else None),
        "next_chapter": next_chapter,
        "next_url": next_url,
    }
