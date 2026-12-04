"""Whole-book views: chapter overview, .docx export and continuity check/fix."""

import re
from io import BytesIO

from flask import Blueprint, jsonify, render_template, request, send_file

from agents import ContextTooLongError, estimate_tokens
from book_export import build_book_docx, build_book_epub, build_book_markdown, collect_chapters
from budget import batch_chapters, take_within
from parsers import locate_passage, parse_continuity_report, parse_fix_report
from project import paths
from i18n import t
from routes.common import make_agents, requires
from storage import (
    book_version_path,
    get_book_style,
    chapter_book_text,
    get_chapter_settings,
    get_chapters,
    get_characters,
    get_settings,
    get_synopsis,
    get_world_theme,
    manuscript_text,
    read_text,
    write_text,
)
from story import (
    load_notes,
    notes_enabled,
    notes_status,
    save_notes,
    story_bible,
    summaries_except,
    update_notes_iter,
)
from streaming import stream_llm, stream_payloads

bp = Blueprint("book", __name__)

DOCX_MIMETYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@bp.route("/chapters", methods=["GET"])
@requires("synopsis")
def chapters_list():
    chapters = get_chapters()
    completed = {ch["number"] for ch in collect_chapters()}
    book_stats = {
        "total_chapters": len(chapters),
        "completed_chapters": len(completed),
        "ready": bool(completed),
        "unwritten": sum(1 for c in chapters if not (c["has_content"] or c["has_been_reviewed"])),
    }
    # Defaults for "write all chapters": the minimum of the last chapter that has one
    stored = get_settings().get("chapters", {})
    configured = [c["chapter_number"] for c in chapters if stored.get(str(c["chapter_number"]), {}).get("min_words")]
    write_defaults = {
        "min_words": get_chapter_settings(configured[-1])["min_words"] if configured else "3000",
        "style": get_book_style(),
    }
    return render_template(
        "chapters.html", chapters=chapters, book_stats=book_stats, write_defaults=write_defaults
    )


EXPORT_FORMATS = {
    # format: (builder, mimetype, extension, name for error messages)
    "docx": (build_book_docx, DOCX_MIMETYPE, "docx", "Word document"),
    "epub": (build_book_epub, "application/epub+zip", "epub", "EPUB e-book"),
    "md": (lambda name: build_book_markdown(name).encode("utf-8"), "text/markdown; charset=utf-8", "md", "Markdown file"),
}


@bp.route("/export_book", methods=["GET"])
def export_book():
    """Compile all chapters into a download: ?format=docx (default), epub or md."""
    fmt = (request.args.get("format") or "docx").lower()
    if fmt not in EXPORT_FORMATS:
        return jsonify({"error": f"Unknown format: {fmt}"}), 400
    if not collect_chapters():
        return jsonify({"error": "No chapter content found. Generate or review chapters first."}), 400
    builder, mimetype, extension, kind = EXPORT_FORMATS[fmt]
    project_name = paths().name
    try:
        data = builder(project_name)
    except Exception as e:
        return jsonify({"error": f"Failed to generate the {kind}: {e}"}), 500
    return send_file(
        BytesIO(data),
        mimetype=mimetype,
        as_attachment=True,
        download_name=f"{project_name}.{extension}",
    )


@bp.route("/continuity", methods=["GET"])
@requires("synopsis")
def continuity():
    return render_template("continuity.html", chapters=get_chapters())


def _chapter_sizes(chapters, texts, only=None):
    """[(number, estimated tokens)] of chapters with content, in reading order."""
    sizes = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        if only is not None and n not in only:
            continue
        if texts.get(n, "").strip():
            # + header line "--- Chapter n: title ---"
            sizes.append((n, estimate_tokens(texts[n]) + estimate_tokens(ch.get("title", "")) + 8))
    return sizes


def _fixed_prompt_tokens(agents, agent_name, *texts):
    """Tokens of everything in a request except the chapters."""
    return estimate_tokens(agents.system_prompts.get(agent_name, "") + "".join(texts)) + 600


@bp.route("/continuity_check_stream", methods=["POST"])
def continuity_check_stream():
    """Check the whole manuscript for continuity issues (streaming).

    When the book does not fit into the model's context window, it is checked in
    batches of consecutive chapters (each overlapping the previous batch by one
    chapter), and the reports are streamed one after another.
    """
    chapters = get_chapters()
    texts = {ch["chapter_number"]: chapter_book_text(ch["chapter_number"]) for ch in chapters}
    characters, world_theme, synopsis = get_characters(), get_world_theme(), get_synopsis()
    agents = make_agents()
    agents.create_agents("", 0)

    budget = agents.input_budget()
    fixed = _fixed_prompt_tokens(agents, "continuity_checker", characters, world_theme, synopsis)
    sizes = _chapter_sizes(chapters, texts)
    if budget and fixed >= budget:
        raise ContextTooLongError(fixed, budget, agents.context_size)
    batches = batch_chapters(sizes, budget - fixed if budget else 0)

    if len(batches) <= 1:
        return stream_llm(agents.run_continuity_check_stream(
            characters, world_theme, synopsis, manuscript_text(chapters)
        ))

    # Checked in parts: each part also gets the summaries of the other chapters and the
    # facts established before it (from the story bible), so contradictions across parts
    # can still be found. That reference takes a fifth of the room for chapters.
    use_notes = notes_enabled()
    if use_notes:
        reserve = (budget - fixed) // 5
        batches = batch_chapters(sizes, budget - fixed - reserve)

    def payloads():
        if use_notes:
            for stage in update_notes_iter(agents, chapters):
                yield stage
        for i, batch in enumerate(batches, 1):
            span = f"{batch[0]}" if len(batch) == 1 else f"{batch[0]}–{batch[-1]}"
            yield {"stage": "check", "label": f"{t('Checking chapters')} {span}", "index": i, "total": len(batches)}
            separator = "\n\n" if i > 1 else ""
            yield {"content": f"{separator}===== Part {i} of {len(batches)}: chapters {span} =====\n\n"}
            note = (
                f"The book is too long to check at once, so it is checked in {len(batches)} parts. "
                f"This part contains chapters {span}. Report only issues found in these chapters."
            )
            if use_notes:
                others = summaries_except(chapters, set(batch), reserve * 2 // 3)
                facts = story_bible(chapters, upto=batch[0], max_tokens=reserve // 3)
                if others:
                    note += (
                        "\n\nSUMMARIES OF THE OTHER CHAPTERS (for reference; an issue may be a "
                        "contradiction with them, but quote evidence only from this part):\n" + others
                    )
                if facts:
                    note += "\n\nFACTS ESTABLISHED IN EARLIER CHAPTERS:\n" + facts
            for chunk in agents.run_continuity_check_stream(
                characters, world_theme, synopsis, manuscript_text(chapters, only=batch), note
            ):
                if chunk.content:
                    yield {"content": chunk.content}

    return stream_payloads(payloads())


# ---------------------------------------------------------------- continuity fixes
#
# Every issue in the report is fixed on its own: the fixer sees only that issue and the
# chapter(s) it names. Each proposed "Old Text" is located in the chapter text (allowing
# for changed quote marks, dashes, line breaks and markdown); if any cannot be found the
# fixer is asked once more with that feedback. The page then shows every fix as an
# editable card, and only the fixes the user selects are applied.

MAX_FIX_ATTEMPTS = 2


def _locate_in_chapters(old_text, preferred, texts):
    """Find old_text, trying the preferred chapters first. Returns (chapter, start, end, method)."""
    order = [n for n in preferred if n in texts] + [n for n in texts if n not in preferred]
    for number in order:
        found = locate_passage(texts[number], old_text)
        if found:
            return (number,) + found
    return None


def _is_unable(fix):
    return fix["old"].strip().upper().startswith("UNABLE TO FIX")


def _check_fix(fix, scope, texts):
    """Validate one proposed fix against the current chapter texts."""
    result = {"chapter": fix["chapter"], "old": fix["old"], "new": fix["new"]}
    if _is_unable(fix):
        reason = re.sub(r"^\s*UNABLE TO FIX\s*:?\s*", "", fix["new"], flags=re.IGNORECASE)
        return {**result, "status": "unable", "reason": reason or "The AI could not fix this issue."}
    preferred = [fix["chapter"]] + [n for n in scope if n != fix["chapter"]]
    found = _locate_in_chapters(fix["old"], preferred, texts)
    if not found:
        return {**result, "status": "not_found",
                "reason": "Old Text was not found in the chapter. Edit it to match the chapter text."}
    number, start, end, method = found
    matched = texts[number][start:end]
    if " ".join(matched.split()) == " ".join(fix["new"].split()):
        return {**result, "chapter": number, "old": matched, "status": "unchanged",
                "reason": "The corrected text is the same as the original."}
    note = None
    if number != fix["chapter"]:
        note = f"Found in chapter {number} (the AI said chapter {fix['chapter']})."
    elif method == "fuzzy":
        note = "Matched a very similar passage; check the Old Text before applying."
    return {**result, "chapter": number, "old": matched, "status": "ready", "match": method, "reason": note}


def _fix_issue(agents, issue, chapters, texts, refs):
    """Get validated fixes for one issue (with one retry on bad Old Text or bad format)."""
    with_content = [n for n, t in texts.items() if t.strip()]
    scope = [n for n in issue["chapters"] if n in with_content] or with_content
    budget = agents.input_budget()
    if budget:
        fixed = _fixed_prompt_tokens(agents, "continuity_fixer", issue["text"], *refs)
        scope = take_within(_chapter_sizes(chapters, texts, only=set(scope)), budget - fixed) or scope[:1]
    chapters_content = manuscript_text(chapters, only=scope)

    ready, problems, feedback = {}, [], ""
    for _attempt in range(MAX_FIX_ATTEMPTS):
        answer = agents.fix_continuity_issue(issue["text"], chapters_content, *refs, feedback=feedback)
        fixes, errors = parse_fix_report(answer)
        checked = [_check_fix(f, scope, texts) for f in fixes]
        for c in checked:
            if c["status"] in ("ready", "unchanged"):
                ready.setdefault((c["chapter"], c["old"]), c)
        problems = [c for c in checked if c["status"] == "not_found"]
        unable = [c for c in checked if c["status"] == "unable"]
        if not errors and not problems and checked:
            break
        if unable and not problems and not ready:
            break  # the AI says it cannot be done: don't ask again
        lines = [f"- Old Text not found in the chapter: {c['old'][:300]}" for c in problems]
        lines += [f"- {e}" for e in errors]
        if not checked and not errors:
            lines.append("- No FIX blocks were found in your answer.")
        feedback = "\n".join(lines)

    results = list(ready.values())
    if not any(r["status"] == "ready" for r in results):
        results += problems or unable or []
    if not results:
        results.append({"chapter": scope[0] if scope else None, "old": "", "new": "", "status": "not_found",
                        "reason": "The AI did not return a usable fix. Write the change yourself below."})
    return results


@bp.route("/continuity_fix_stream", methods=["POST"])
def continuity_fix_stream():
    """Stream one validated fix suggestion per issue of a continuity report."""
    report = (request.json or {}).get("continuity_report", "")
    issues = parse_continuity_report(report)
    if not issues and report.strip():
        # Unstructured report: treat it as a single issue spanning all chapters.
        issues = [{"id": 1, "category": "Continuity", "severity": "", "chapters": [],
                   "issue": "", "recommendation": "", "text": report}]

    chapters = get_chapters()
    texts = {ch["chapter_number"]: chapter_book_text(ch["chapter_number"]) for ch in chapters}
    refs = (get_characters(), get_world_theme(), get_synopsis())
    agents = make_agents()
    agents.create_agents("", 0)

    def payloads():
        yield {"issues_total": len(issues)}
        for issue in issues:
            yield {"progress": {"index": issue["id"], "total": len(issues), "category": issue["category"]}}
            try:
                results = _fix_issue(agents, issue, chapters, texts, refs)
            except Exception as e:  # one failing issue must not stop the others
                results = [{"chapter": None, "old": "", "new": "", "status": "error",
                            "reason": f"The AI request failed: {type(e).__name__}: {e}"}]
            for k, r in enumerate(results, 1):
                yield {"fix": {
                    **r,
                    "id": f"{issue['id']}.{k}",
                    "issue_id": issue["id"],
                    "category": issue["category"],
                    "severity": issue["severity"],
                    "issue": issue.get("issue") or issue["text"][:300],
                    "recommendation": issue.get("recommendation", ""),
                }}

    return stream_payloads(payloads())


@bp.route("/continuity_apply_fixes", methods=["POST"])
def continuity_apply_fixes():
    """Apply selected fixes ({"fixes": [{"chapter", "old", "new"}]}) to the chapter files.

    Fixes go into the version of the chapter that is in the book (the reviewed version if
    there is one), and also into the draft when the draft contains the same passage.
    A legacy {"fix_report": "..."} text is still accepted.
    """
    data = request.json or {}
    fixes = data.get("fixes")
    errors = []
    if fixes is None:
        fix_report = data.get("fix_report", "")
        if not fix_report:
            return jsonify({"success": False, "error": "No fixes provided."}), 400
        fixes, errors = parse_fix_report(fix_report)
        if not fixes and errors and errors[0].startswith("No FIX blocks"):
            return jsonify({"success": False, "error": errors[0]}), 400

    p = paths()
    chapters = get_chapters()
    texts = {ch["chapter_number"]: chapter_book_text(ch["chapter_number"]) for ch in chapters}
    changed = set()
    results = []
    fixes_log = []

    for i, fix in enumerate(fixes):
        old = (fix.get("old") or "").strip()
        new = fix.get("new") or ""
        try:
            preferred = [int(fix.get("chapter"))]
        except (TypeError, ValueError):
            preferred = []
        if not old or not new.strip():
            results.append({"index": i, "applied": False, "error": "Old Text and Corrected Text are both required."})
            continue
        found = _locate_in_chapters(old, preferred, texts)
        if not found:
            msg = "Old Text not found in any chapter (it may already have been changed)."
            results.append({"index": i, "applied": False, "error": msg})
            errors.append(f"Fix {i + 1}: {msg}")
            continue
        number, start, end, method = found
        texts[number] = texts[number][:start] + new.strip() + texts[number][end:]
        changed.add(number)
        results.append({"index": i, "applied": True, "chapter": number, "match": method})
        fixes_log.append(f"Chapter {number}: replaced old text with corrected text")

        # Keep the draft in step when the book uses the reviewed version.
        draft_path = p.chapter_file(number)
        if book_version_path(number) != draft_path:
            draft = read_text(draft_path, strip=False)
            located = locate_passage(draft, old)
            if located:
                write_text(draft_path, draft[:located[0]] + new.strip() + draft[located[1]:])

    for number in changed:
        write_text(book_version_path(number), texts[number])

    return jsonify({
        "success": True,
        "applied_count": sum(1 for r in results if r["applied"]),
        "results": results,
        "errors": errors,
        "fixes_log": fixes_log,
    })


# ---------------------------------------------------------------- story bible
#
# Summary and facts per chapter (see story.py). Shown and edited here; refreshed by the
# writer, the review and the continuity check when a chapter changed, or here on demand.


@bp.route("/story_bible", methods=["GET"])
def story_bible_page():
    chapters = get_chapters()
    entries = []
    for ch in sorted(chapters, key=lambda c: c["chapter_number"]):
        n = ch["chapter_number"]
        text = chapter_book_text(n)
        notes = load_notes(n) or {}
        entries.append({
            "number": n,
            "title": ch.get("title", ""),
            "has_text": bool(text.strip()),
            "status": notes_status(n, text) if text.strip() else "no_text",
            "summary": notes.get("summary", ""),
            "facts": notes.get("facts", ""),
            "summary_edited": bool(notes.get("summary_edited")),
            "facts_edited": bool(notes.get("facts_edited")),
        })
    return render_template("story_bible.html", entries=entries, notes_enabled=notes_enabled())


@bp.route("/story_bible/<int:chapter_number>", methods=["POST"])
def story_bible_save(chapter_number):
    """Save edited summary/facts. Edited parts are kept when the notes are refreshed."""
    data = request.json or {}
    notes = load_notes(chapter_number)
    if notes is None:
        return jsonify({"success": False, "error": "This chapter has no notes yet. Update the story bible first."}), 404
    for key in ("summary", "facts"):
        if key in data and (data[key] or "").strip() != (notes.get(key) or "").strip():
            notes[key] = (data[key] or "").strip()
            notes[f"{key}_edited"] = True
    save_notes(chapter_number, notes)
    return jsonify({"success": True})


@bp.route("/story_bible_stream", methods=["POST"])
def story_bible_stream():
    """Refresh notes of changed chapters, or of the given chapters with force=true
    (this also replaces edited parts)."""
    data = request.json or {}
    numbers = data.get("chapters")
    numbers = [int(n) for n in numbers] if numbers else None
    agents = make_agents()
    agents.create_agents("", 0)
    return stream_payloads(update_notes_iter(
        agents, get_chapters(), numbers=numbers, force=bool(data.get("force"))
    ))
