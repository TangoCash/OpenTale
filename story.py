"""Chapter summaries and the story bible (facts established per chapter).

For every chapter the model writes a short summary and a list of facts. They are stored in
chapters/chapter_N_notes.json together with a hash of the chapter text they describe,
so they are only regenerated when the chapter changes. Summaries and facts can be edited
on the Story Bible page; edited parts are kept when the chapter changes and marked as
possibly outdated instead.

Used by: the writer and the review pipeline ("story so far" + established facts) and the
continuity check (facts as reference; summaries of the chapters outside a batch).
"""

import hashlib
import json
import os
import re
import time
from typing import Callable, Dict, Iterator, List, Optional

from agents import estimate_tokens
from config import _load_config_file
from i18n import t
from project import paths
from storage import chapter_book_text, get_characters, write_json

NOTES_KIND = "notes"


def notes_enabled() -> bool:
    """The "story_notes_enabled" setting (on by default)."""
    return bool(_load_config_file().get("story_notes_enabled", True))


def _notes_path(chapter_number: int) -> str:
    return os.path.join(paths().chapters_dir, f"chapter_{chapter_number}_{NOTES_KIND}.json")


def _hash(text: str) -> str:
    return hashlib.sha1((text or "").strip().encode("utf-8")).hexdigest()


def load_notes(chapter_number: int) -> Optional[Dict]:
    path = _notes_path(chapter_number)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def save_notes(chapter_number: int, notes: Dict):
    write_json(_notes_path(chapter_number), notes)


def notes_status(chapter_number: int, text: Optional[str] = None) -> str:
    """"missing" (no chapter text or no notes), "outdated" or "current"."""
    text = chapter_book_text(chapter_number) if text is None else text
    notes = load_notes(chapter_number)
    if not text.strip() or not notes:
        return "missing"
    return "current" if notes.get("source_hash") == _hash(text) else "outdated"


def parse_summary_answer(answer: str):
    """Split the model's "SUMMARY: ... FACTS: ..." answer."""
    answer = (answer or "").strip()
    m = re.search(r"(?is)\bSUMMARY\s*:\s*(.*?)(?:\n\s*\**FACTS\s*:\**\s*(.*))?$", answer)
    if not m:
        return answer, ""
    summary = m.group(1).strip().strip("*").strip()
    facts = (m.group(2) or "").strip()
    return summary, facts


def outdated_chapters(chapters: List[Dict], numbers: Optional[List[int]] = None, force: bool = False) -> List[Dict]:
    """Chapters with text whose notes are missing or outdated (all with text if force)."""
    todo = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        if numbers is not None and n not in numbers:
            continue
        text = chapter_book_text(n)
        if text.strip() and (force or notes_status(n, text) != "current"):
            todo.append(ch)
    return todo


def refresh_notes(agents, chapter: Dict, force: bool = False) -> Dict:
    """Ask the model for a chapter's summary and facts and save them. Parts edited by
    the user are kept (unless force)."""
    n = chapter["chapter_number"]
    text = chapter_book_text(n)
    summary, facts = parse_summary_answer(
        agents.summarize_chapter(n, chapter.get("title", ""), text, characters=get_characters())
    )
    old = load_notes(n) or {}
    keep_summary = bool(old.get("summary_edited")) and not force
    keep_facts = bool(old.get("facts_edited")) and not force
    notes = {
        "source_hash": _hash(text),
        "updated": time.time(),
        "summary": old.get("summary", "") if keep_summary else summary,
        "facts": old.get("facts", "") if keep_facts else facts,
        "summary_edited": keep_summary,
        "facts_edited": keep_facts,
    }
    save_notes(n, notes)
    return notes


def update_notes_iter(agents, chapters: List[Dict], numbers: Optional[List[int]] = None,
                      force: bool = False, skip_errors: bool = True) -> Iterator[Dict]:
    """Refresh outdated notes, yielding a stage payload before each chapter (for streams).
    With skip_errors a failing chapter is reported as a warning and skipped, so writing
    can go on with the notes that exist."""
    todo = outdated_chapters(chapters, numbers, force)
    for i, ch in enumerate(todo, 1):
        n = ch["chapter_number"]
        yield {"stage": "notes", "label": f"{t('Summarising chapter')} {n}", "index": i, "total": len(todo)}
        try:
            refresh_notes(agents, ch, force)
        except Exception as exc:
            if not skip_errors:
                raise
            yield {"warning": f"{t('Could not summarise chapter')} {n}: {exc}"}


def update_notes(agents, chapters: List[Dict], numbers: Optional[List[int]] = None, force: bool = False,
                 progress: Optional[Callable[[int, int, Dict], None]] = None) -> List[int]:
    """Create or refresh notes for chapters whose text changed (or all with force).
    Returns the chapter numbers that were updated. Edited parts are kept."""
    todo = outdated_chapters(chapters, numbers, force)
    for i, ch in enumerate(todo, 1):
        if progress:
            progress(i, len(todo), ch)
        refresh_notes(agents, ch, force)
    return [ch["chapter_number"] for ch in todo]


def _trim_to_budget(parts: List[str], max_tokens: int, keep: str = "last") -> List[str]:
    """Drop parts (oldest first by default) until the rest fits into max_tokens."""
    if max_tokens <= 0:
        return parts
    parts = list(parts)
    while parts and estimate_tokens("\n\n".join(parts)) > max_tokens:
        parts.pop(0 if keep == "last" else -1)
    return parts


def story_so_far(chapters: List[Dict], before: int, max_tokens: int = 0) -> str:
    """Summaries of the chapters before `before` (oldest dropped first if too long)."""
    parts = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        if n >= before:
            break
        notes = load_notes(n)
        if notes and notes.get("summary"):
            parts.append(f"Chapter {n}: {ch.get('title', '')}\n{notes['summary']}")
    return "\n\n".join(_trim_to_budget(parts, max_tokens))


def summaries_except(chapters: List[Dict], exclude, max_tokens: int = 0) -> str:
    """Summaries of all chapters not in `exclude` (for checking a book in parts)."""
    parts = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        if n in exclude:
            continue
        notes = load_notes(n)
        if notes and notes.get("summary"):
            parts.append(f"Chapter {n}: {ch.get('title', '')}\n{notes['summary']}")
    return "\n\n".join(_trim_to_budget(parts, max_tokens))


def story_bible(chapters: List[Dict], upto: Optional[int] = None, max_tokens: int = 0) -> str:
    """Facts established per chapter (chapters before `upto`, or all)."""
    parts = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        if upto is not None and n >= upto:
            break
        notes = load_notes(n)
        if notes and notes.get("facts"):
            parts.append(f"From chapter {n}: {ch.get('title', '')}\n{notes['facts']}")
    return "\n\n".join(_trim_to_budget(parts, max_tokens))


def writer_context(chapters: List[Dict], chapter_number: int, last_chapter_end: str, budget: int = 0) -> str:
    """Context for writing/revising a chapter: story so far, established facts and the
    end of the previous chapter. budget: max tokens for the summaries + facts (0 = no limit)."""
    share = budget // 2 if budget else 0
    summary = story_so_far(chapters, chapter_number, share)
    facts = story_bible(chapters, upto=chapter_number, max_tokens=share)
    parts = []
    if summary:
        parts.append("STORY SO FAR (summaries of the previous chapters):\n" + summary)
    if facts:
        parts.append("ESTABLISHED FACTS (must stay consistent):\n" + facts)
    if last_chapter_end:
        parts.append("END OF THE PREVIOUS CHAPTER:\n" + last_chapter_end)
    return "\n\n".join(parts)
