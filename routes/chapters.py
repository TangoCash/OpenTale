"""Chapter writing, review, inline editing, scenes, action beats and research."""

import json
import os

from flask import Blueprint, Response, jsonify, render_template, request

import prompts
from agents import REVISION_AGENT_LABELS, REVISION_AGENTS
from config import _load_config_file
from project import TEXT_EXTENSION, paths
from parsers import parse_variants
from routes.common import fmt_user, make_agents
from storage import (
    book_language,
    count_words,
    find_chapter,
    get_action_beats,
    get_book_style,
    get_chapter_settings,
    get_chapters,
    get_characters,
    get_master_prompt,
    get_paginated_chapters,
    get_paginated_chapters_from_request,
    get_settings,
    get_previous_chapter_context,
    get_world_theme,
    list_versions,
    read_text,
    read_version,
    update_chapter_settings,
    write_text,
)
from i18n import t
from story import notes_enabled, update_notes_iter, writer_context
from streaming import stream_llm, stream_payloads

bp = Blueprint("chapters", __name__)


def _not_found_json(chapter_number):
    return Response(
        json.dumps({"error": f"Chapter {chapter_number} not found"}),
        status=404,
        mimetype="application/json",
    )


def _min_tokens(min_words) -> int:
    return int(int(min_words) / 0.75)


def _chapter_outline(chapter_data, additional_context):
    if additional_context:
        return f"{chapter_data['prompt']}\n\n{additional_context}"
    return chapter_data["prompt"]


def _research_host() -> str:
    """The SearXNG host when the research agent is enabled, else ""."""
    cfg = _load_config_file()
    host = (cfg.get("searxng_host") or "").strip()
    return host if cfg.get("research_agent_enabled", False) else ""


def research_engines() -> str:
    """The SearXNG engines from the configuration, normalised ("bing,mojeek"); "" = defaults."""
    raw = _load_config_file().get("searxng_engines") or ""
    return ",".join(e.strip().lower() for e in raw.replace(";", ",").split(",") if e.strip())


def _research_brief(agents, chapter_number, chapter_data, chapter_outline, world_theme, characters,
                    story_so_far=""):
    """Research brief for a chapter when the research agent is enabled. Never raises.

    story_so_far (summaries, facts, end of the previous chapter) and the previous chapter's
    brief are passed on, so the research continues where the story stands."""
    host = _research_host()
    if not host:
        return ""
    try:
        results = agents.fetch_research_results(
            host, chapter_data["title"], chapter_outline, world_theme, characters, story_so_far,
            engines=research_engines(),
        )
        previous_brief = read_text(paths().chapter_file(chapter_number - 1, "research_brief")) \
            if chapter_number > 1 else ""
        brief = agents.generate_research_brief(
            chapter_data["title"], chapter_outline, world_theme, characters, results,
            story_so_far=story_so_far, previous_brief=previous_brief,
        )
        write_text(paths().chapter_file(chapter_number, "research_brief"), brief)
        return brief
    except Exception:
        return ""  # research must never block chapter generation


def research_stream(agents, chapter_number, chapter_data, chapter_outline, world_theme, characters,
                    story_so_far="", reuse=False):
    """Generator: yields a stage payload while researching and returns the brief.
    reuse: take the chapter's saved brief if there is one (e.g. when reviewing)."""
    if not _research_host():
        return ""
    if reuse:
        saved = read_text(paths().chapter_file(chapter_number, "research_brief"))
        if saved:
            return saved
    yield {"stage": "research", "label": t("Researching background"), "index": 1, "total": 1}
    brief = _research_brief(agents, chapter_number, chapter_data, chapter_outline, world_theme,
                            characters, story_so_far)
    problem = agents.research_problem() if hasattr(agents, "research_problem") else ""
    if problem:
        yield {"warning": f"{t('The web search found nothing that fits the chapter; the research brief uses general knowledge only. Search engines not answering:')} {problem}"}
    return brief


def previous_context_stream(agents, chapters, chapter_number, refresh=True):
    """Generator: refreshes the notes of earlier chapters (yielding stage payloads) and
    returns the "previous chapters" context: story so far, established facts and the end
    of the previous chapter. Use with `ctx = yield from ...` or drain()."""
    last_end = get_previous_chapter_context(chapter_number)
    if chapter_number <= 1 or not notes_enabled():
        return last_end
    if refresh:
        earlier = [c["chapter_number"] for c in chapters if c["chapter_number"] < chapter_number]
        yield from update_notes_iter(agents, chapters, numbers=earlier)
    budget = agents.input_budget()
    # A quarter of the prompt for summaries and facts; a fixed cap if the context size is unknown
    return writer_context(chapters, chapter_number, last_end, budget // 4 if budget else 6000)


MAX_EXTEND_ROUNDS = 3
EXTEND_UNTIL = 0.9  # extend while the chapter has less than 90 % of its minimum words


def extend_to_minimum(agents, text, info):
    """Generator: while the chapter is clearly shorter than its minimum, ask the writer to
    continue it (at most MAX_EXTEND_ROUNDS times). Yields stage and content payloads; the
    content is appended to the chapter, separated by a blank line."""
    try:
        min_words = int(info.get("min_words") or 0)
    except (TypeError, ValueError):
        min_words = 0
    for round_ in range(1, MAX_EXTEND_ROUNDS + 1):
        words = count_words(text)
        if not min_words or not text.strip() or words >= min_words * EXTEND_UNTIL:
            return
        yield {
            "stage": "extend",
            "label": f"{t('Chapter is too short')} ({words:,}/{min_words:,} {t('words')}), {t('writing more')}",
            "index": round_,
            "total": MAX_EXTEND_ROUNDS,
        }
        prompt = fmt_user(
            prompts.CHAPTER_EXTEND_PROMPT,
            chapter_number=info["chapter_number"],
            chapter_title=info["chapter_title"],
            chapter_outline=info["chapter_outline"],
            characters=info["characters"],
            min_words=min_words,
            current_words=words,
            missing_words=min_words - words,
            point_of_view=info["point_of_view"],
            tense=info["tense"],
            language=info["language"],
            chapter_so_far=text,
        )
        added = []
        for chunk in agents.generate_content_stream("writer", prompt):
            if chunk.content:
                if not added:
                    yield {"content": "\n\n"}
                    text += "\n\n"
                added.append(chunk.content)
                yield {"content": chunk.content}
        if not "".join(added).strip():
            return  # the model has nothing more to add
        text += "".join(added)


def drain(gen):
    """Run a generator to its end and return its return value (payloads are dropped)."""
    while True:
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value


# ---------------------------------------------------------------- chapter page

@bp.route("/chapter/<int:chapter_number>", methods=["GET", "POST"])
def chapter(chapter_number):
    """Show a chapter (GET) or generate it without streaming (POST)."""
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return render_template("error.html", message=f"Chapter {chapter_number} not found")

    if request.method == "POST":
        form = request.form
        style = get_book_style()
        point_of_view, tense = style["point_of_view"], style["tense"]
        min_words = form.get("min_words") or get_chapter_settings(chapter_number)["min_words"]
        update_chapter_settings(chapter_number, min_words=min_words)

        world_theme = get_world_theme()
        agents = make_agents(chapters)
        agents.create_agents(world_theme, len(chapters))
        previous_context = drain(previous_context_stream(agents, chapters, chapter_number))
        user_prompt = fmt_user(
            prompts.CHAPTER_GENERATION_PROMPT,
            master_prompt=form.get("master_prompt", ""),
            chapter_number=chapter_number,
            chapter_title=chapter_data["title"],
            chapter_outline=_chapter_outline(chapter_data, form.get("additional_context", "")),
            world_theme=world_theme,
            relevant_characters=get_characters(),
            scene_details="",
            action_beats=form.get("action_beats_content", ""),
            previous_context=previous_context,
            research_brief="",
            point_of_view=point_of_view,
            tense=tense,
            min_words=min_words,
            min_tokens=_min_tokens(min_words),
            language=book_language(),
        )
        content = agents.generate_content("writer", user_prompt).strip()
        write_text(paths().chapter_file(chapter_number), content)
        return jsonify({"chapter_content": content})

    style = get_chapter_settings(chapter_number)
    return render_template(
        "chapter.html",
        chapter=chapter_data,
        chapter_content=read_text(paths().chapter_file(chapter_number)),
        action_beats_content=get_action_beats(chapter_number),
        chapters=chapters,
        chapters_paginated=get_paginated_chapters_from_request(request, chapters, chapter_number),
        master_prompt=get_master_prompt(),
        **style,
    )


def _handle_chapter_stream(chapter_number, agent_name):
    """Stream a chapter from the writer, or run the multi-agent review ("editor")."""
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return _not_found_json(chapter_number)

    data = request.json or {}
    master_prompt = data.get("master_prompt", "")
    # POV and tense belong to the whole book (the "Language & narration" step)
    style = get_book_style()
    point_of_view, tense = style["point_of_view"], style["tense"]
    min_words = data.get("min_words") or get_chapter_settings(chapter_number)["min_words"]
    action_beats = data.get("action_beats_content", "")
    show_prompt = data.get("show_prompt", False)
    chapter_content = data.get("chapter_content", "")
    update_chapter_settings(chapter_number, min_words=min_words)

    world_theme = get_world_theme()
    characters = get_characters()
    language = book_language()
    chapter_outline = _chapter_outline(chapter_data, data.get("additional_context", ""))

    agents = make_agents(chapters)
    agents.create_agents(world_theme, len(chapters))

    # Research runs inside the job, after the notes are refreshed (see the payload generators);
    # the prompt preview shows the brief saved last time.
    research_brief = read_text(paths().chapter_file(chapter_number, "research_brief")) if show_prompt else ""
    p = paths()
    extend_info = {
        "chapter_number": chapter_number,
        "chapter_title": chapter_data["title"],
        "chapter_outline": chapter_outline,
        "characters": characters,
        "min_words": min_words,
        "point_of_view": point_of_view,
        "tense": tense,
        "language": language,
    }
    # The prompt preview only uses the notes that exist; a real run refreshes them first.
    previous_context = (
        drain(previous_context_stream(agents, chapters, chapter_number, refresh=False))
        if show_prompt else ""
    )

    # Editor -> multi-agent revision pipeline
    if agent_name == "editor":
        revision_context = {
            "chapter_number": chapter_number,
            "chapter_title": chapter_data["title"],
            "chapter_content": chapter_content,
            "chapter_outline": chapter_outline,
            "world_theme": world_theme,
            "characters": characters,
            "action_beats": action_beats,
            "previous_context": previous_context,
            "research_brief": research_brief,
            "master_prompt": master_prompt,
            "point_of_view": point_of_view,
            "tense": tense,
            "min_words": min_words,
            "language": language,
        }
        if show_prompt:
            pipeline = "Chapter Review Pipeline (multi-agent):\n\n" + "\n".join(
                f"{i}. {REVISION_AGENT_LABELS.get(name, name)}"
                for i, name in enumerate(REVISION_AGENTS, 1)
            )
            system_prompt = (
                pipeline
                + "\n\n--- First agent system prompt ---\n\n"
                + agents.system_prompts.get(REVISION_AGENTS[0], "")
            )
            user_prompt = agents._build_revision_prompt(
                chapter_number=chapter_number,
                chapter_title=chapter_data["title"],
                chapter_content=chapter_content,
                chapter_outline=chapter_outline,
                world_theme=world_theme,
                characters=characters,
                action_beats=action_beats,
                previous_context=previous_context,
                research_brief=research_brief,
                master_prompt=master_prompt,
                point_of_view=point_of_view,
                tense=tense,
                min_words=min_words,
                language=language,
            )
            return jsonify({"system_prompt": system_prompt, "user_prompt": user_prompt})

        editor_path = p.chapter_file(chapter_number, "editor")

        def review_payloads():
            context = yield from previous_context_stream(agents, chapters, chapter_number)
            revision_context["previous_context"] = context
            revision_context["research_brief"] = yield from research_stream(
                agents, chapter_number, chapter_data, chapter_outline, world_theme, characters,
                story_so_far=context, reuse=True,
            )
            text = []
            for payload in agents.revise_chapter_stream(revision_context):
                if "label" in payload:
                    payload = {**payload, "label": t(payload["label"])}
                if payload.get("content"):
                    text.append(payload["content"])
                yield payload
            yield from extend_to_minimum(agents, "".join(text), extend_info)

        return stream_payloads(review_payloads(), lambda text: write_text(editor_path, text))

    # Writer -> single-agent chapter generation
    def writer_prompt(context, brief):
        return fmt_user(
            prompts.CHAPTER_GENERATION_PROMPT,
            master_prompt=master_prompt,
            chapter_number=chapter_number,
            chapter_title=chapter_data["title"],
            chapter_outline=chapter_outline,
            world_theme=world_theme,
            relevant_characters=characters,
            scene_details="",
            action_beats=action_beats,
            previous_context=context,
            research_brief=brief,
            point_of_view=point_of_view,
            tense=tense,
            min_words=min_words,
            min_tokens=_min_tokens(min_words),
            language=language,
        )

    if show_prompt:
        return jsonify({
            "system_prompt": agents.system_prompts.get(agent_name, ""),
            "user_prompt": writer_prompt(previous_context, research_brief),
        })

    def writer_payloads():
        context = yield from previous_context_stream(agents, chapters, chapter_number)
        brief = yield from research_stream(
            agents, chapter_number, chapter_data, chapter_outline, world_theme, characters,
            story_so_far=context,
        )
        text = []
        for chunk in agents.generate_content_stream(agent_name, writer_prompt(context, brief)):
            if chunk.content:
                text.append(chunk.content)
                yield {"content": chunk.content}
        yield from extend_to_minimum(agents, "".join(text), extend_info)

    chapter_path = p.chapter_file(chapter_number)
    return stream_payloads(writer_payloads(), lambda text: write_text(chapter_path, text))


@bp.route("/chapter_stream/<int:chapter_number>", methods=["POST"])
def chapter_stream(chapter_number):
    return _handle_chapter_stream(chapter_number, "writer")


@bp.route("/chapter_editor_stream/<int:chapter_number>", methods=["POST"])
def chapter_editor_stream(chapter_number):
    return _handle_chapter_stream(chapter_number, "editor")


@bp.route("/write_all_chapters_stream", methods=["POST"])
def write_all_chapters_stream():
    """Write every chapter that has no text yet, one after the other, as one background job.
    Each chapter is saved as soon as it is finished, so a cancel keeps the finished ones.
    The minimum words from the request are used for chapters without a minimum of their own;
    POV and tense come from the book's settings."""
    data = request.json or {}
    chapters = get_chapters()
    todo = [c for c in chapters if not (c["has_content"] or c["has_been_reviewed"])]
    if not todo:
        return jsonify({"success": False, "error": t("All chapters already have text.")}), 400

    min_words = str(data.get("min_words") or "3000")
    stored = get_settings().get("chapters", {})
    for c in todo:
        if not stored.get(str(c["chapter_number"]), {}).get("min_words"):
            update_chapter_settings(c["chapter_number"], min_words=min_words)

    world_theme = get_world_theme()
    characters = get_characters()
    language = book_language()
    master_prompt = get_master_prompt()
    agents = make_agents(chapters)
    agents.create_agents(world_theme, len(chapters))
    p = paths()

    def payloads():
        for i, ch in enumerate(todo, 1):
            n = ch["chapter_number"]
            style = get_chapter_settings(n)
            yield {"stage": "chapter", "label": f"{t('Writing chapter')} {n}: {ch['title']}",
                   "index": i, "total": len(todo)}
            current = get_chapters()  # includes the chapters written so far
            context = yield from previous_context_stream(agents, current, n)
            brief = yield from research_stream(
                agents, n, ch, ch["prompt"], world_theme, characters, story_so_far=context
            )
            prompt = fmt_user(
                prompts.CHAPTER_GENERATION_PROMPT,
                master_prompt=master_prompt,
                chapter_number=n,
                chapter_title=ch["title"],
                chapter_outline=ch["prompt"],
                world_theme=world_theme,
                relevant_characters=characters,
                scene_details="",
                action_beats=get_action_beats(n),
                previous_context=context,
                research_brief=brief,
                point_of_view=style["point_of_view"],
                tense=style["tense"],
                min_words=style["min_words"],
                min_tokens=_min_tokens(style["min_words"]),
                language=language,
            )
            parts = []
            for chunk in agents.generate_content_stream("writer", prompt):
                if chunk.content:
                    parts.append(chunk.content)
                    if len(parts) % 40 == 0:  # lets a cancel take effect during a chapter
                        yield {"progress": n, "words": count_words("".join(parts))}
            text = "".join(parts)
            info = {
                "chapter_number": n, "chapter_title": ch["title"], "chapter_outline": ch["prompt"],
                "characters": characters, "min_words": style["min_words"],
                "point_of_view": style["point_of_view"], "tense": style["tense"], "language": language,
            }
            for payload in extend_to_minimum(agents, text, info):
                if "content" in payload:
                    text += payload["content"]
                else:
                    yield payload
            write_text(p.chapter_file(n), text.strip())
            yield {"chapter_done": n, "words": count_words(text), "index": i, "total": len(todo)}

    return stream_payloads(
        payloads(), cancel_message=t("Cancelled. The chapters finished so far are saved.")
    )


@bp.route("/chapter_editor/<int:chapter_number>", methods=["GET"])
def chapter_editor(chapter_number):
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return render_template("error.html", message=f"Chapter {chapter_number} not found")

    p = paths()
    editor_path = p.chapter_file(chapter_number, "editor")
    style = get_chapter_settings(chapter_number)
    return render_template(
        "chapter_editor.html",
        chapter=chapter_data,
        chapters=chapters,
        chapters_paginated=get_paginated_chapters_from_request(request, chapters, chapter_number),
        original_chapter_content=read_text(p.chapter_file(chapter_number), strip=False),
        chapter_content=read_text(editor_path, strip=False),
        has_review=os.path.exists(editor_path),
        previous_context=get_previous_chapter_context(chapter_number),
        master_prompt=get_master_prompt(),
        action_beats_content=get_action_beats(chapter_number),
        min_tokens=_min_tokens(style["min_words"]),
        **style,
    )


# ---------------------------------------------------------------- version history

def _history_kind():
    kind = request.args.get("kind", "")
    if kind not in ("", "editor"):
        raise ValueError("kind must be '' (draft) or 'editor' (reviewed version)")
    return kind


@bp.route("/chapter_history/<int:chapter_number>", methods=["GET"])
def chapter_history(chapter_number):
    """Earlier versions of a chapter (?kind=editor for the reviewed version)."""
    try:
        kind = _history_kind()
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(list_versions(chapter_number, kind))


@bp.route("/chapter_history/<int:chapter_number>/<version_id>", methods=["GET"])
def chapter_version(chapter_number, version_id):
    try:
        return jsonify({"content": read_version(chapter_number, _history_kind(), version_id)})
    except (ValueError, FileNotFoundError):
        return jsonify({"error": "Version not found"}), 404


@bp.route("/chapter_restore/<int:chapter_number>", methods=["POST"])
def chapter_restore(chapter_number):
    """Restore an earlier version. The current text is kept in the history too."""
    data = request.json or {}
    kind = data.get("kind", "")
    if kind not in ("", "editor"):
        return jsonify({"success": False, "error": "Invalid kind"}), 400
    try:
        content = read_version(chapter_number, kind, data.get("version_id", ""))
    except (ValueError, FileNotFoundError):
        return jsonify({"success": False, "error": "Version not found"}), 404
    write_text(paths().chapter_file(chapter_number, kind), content)
    return jsonify({"success": True, "content": content})


# ---------------------------------------------------------------- inline editor

def _inline_stream(agent_name, prompt_template, user_input):
    data = request.json or {}
    context = data.get("context", "")
    if not context:
        return Response(json.dumps({"error": "No context provided"}), status=400, mimetype="application/json")
    agents = make_agents()
    agents.create_agents("", 0)
    user_prompt = fmt_user(prompt_template, context=context, user_input=user_input, action_beats="")
    return stream_llm(agents.generate_content_stream(agent_name, user_prompt))


@bp.route("/inline_llm_continue_stream", methods=["POST"])
def inline_llm_continue_stream():
    return _inline_stream("inline_continuer", prompts.INLINE_CONTINUE_PROMPT, "")


@bp.route("/inline_llm_revise_stream", methods=["POST"])
def inline_llm_revise_stream():
    user_prompt = (request.json or {}).get("user_prompt", "")
    return _inline_stream("inline_reviser", prompts.INLINE_REVISE_PROMPT, user_prompt)


INLINE_CONTEXT_CHARS = 1500  # text before/after the selection sent along for a seamless fit
MAX_SUGGESTIONS = 5


@bp.route("/inline_suggestions", methods=["POST"])
def inline_suggestions():
    """Alternative versions of a selected passage (editor right-click menu).
    JSON: text, action (a key of prompts.INLINE_ACTIONS or "custom" with instruction),
    before/after (surrounding text), count. Returns {"suggestions": [...]}."""
    data = request.json or {}
    text = (data.get("text") or "").strip()
    action = data.get("action", "")
    if not text:
        return jsonify({"error": "No text selected"}), 400
    if action == "custom":
        instruction = (data.get("instruction") or "").strip()
        if not instruction:
            return jsonify({"error": "No instruction given"}), 400
    elif action in prompts.INLINE_ACTIONS:
        instruction = prompts.INLINE_ACTIONS[action]
    else:
        return jsonify({"error": f"Unknown action: {action}"}), 400
    try:
        count = max(1, min(MAX_SUGGESTIONS, int(data.get("count", 3))))
    except (TypeError, ValueError):
        count = 3

    agents = make_agents()
    agents.create_agents("", 0)
    prompt = fmt_user(
        prompts.INLINE_VARIANTS_PROMPT,
        count=count,
        instruction=instruction,
        passage=text,
        before=(data.get("before") or "")[-INLINE_CONTEXT_CHARS:] or "(start of the chapter)",
        after=(data.get("after") or "")[:INLINE_CONTEXT_CHARS] or "(end of the chapter)",
    )
    suggestions = parse_variants(agents.generate_content("inline_reviser", prompt), MAX_SUGGESTIONS)
    if not suggestions:
        return jsonify({"error": "The AI returned no suggestions. Please try again."}), 502
    return jsonify({"suggestions": suggestions})


# ---------------------------------------------------------------- saving

@bp.route("/save_chapter/<int:chapter_number>", methods=["POST"])
def save_chapter(chapter_number):
    write_text(paths().chapter_file(chapter_number), request.form.get("chapter_content", "").strip())
    return jsonify({"success": True})


@bp.route("/save_chapter_editor/<int:chapter_number>", methods=["POST"])
def save_chapter_editor(chapter_number):
    write_text(
        paths().chapter_file(chapter_number, "editor"),
        request.form.get("chapter_content", "").strip(),
    )
    return jsonify({"success": True})


@bp.route("/save_master_prompt", methods=["POST"])
def save_master_prompt():
    write_text(paths().master_prompt_file, request.form.get("master_prompt", ""))
    return jsonify({"success": True})


@bp.route("/save_chapter_style/<int:chapter_number>", methods=["POST"])
def save_chapter_style(chapter_number):
    data = request.json or {}
    update_chapter_settings(chapter_number, min_words=data.get("min_words"))
    return jsonify({"success": True})


# ---------------------------------------------------------------- scenes

def _scene_number(filename: str) -> int:
    return int(filename.split("_")[1].split(".")[0])


@bp.route("/scene/<int:chapter_number>", methods=["GET", "POST"])
def scene(chapter_number):
    chapters = get_chapters()
    p = paths()
    chapter_data = find_chapter(chapters, chapter_number) or {
        "chapter_number": chapter_number,
        "title": f"Chapter {chapter_number}",
        "prompt": "Chapter content from file"
        if os.path.exists(p.chapter_file(chapter_number))
        else "No chapter outline available",
    }
    scene_dir = p.scenes_dir(chapter_number)

    if request.method == "POST":
        world_theme = get_world_theme()
        agents = make_agents(chapters)
        agents.create_agents(world_theme, len(chapters) if chapters else 1)
        user_prompt = fmt_user(
            prompts.SCENE_GENERATION_PROMPT,
            chapter_number=chapter_number,
            chapter_title=chapter_data.get("title", f"Chapter {chapter_number}"),
            chapter_outline=chapter_data.get("prompt", ""),
            world_theme=world_theme,
            relevant_characters=get_characters(),
            previous_context=get_previous_chapter_context(chapter_number),
            language=book_language(),
        )
        scene_content = agents.generate_content("writer", user_prompt)
        os.makedirs(scene_dir, exist_ok=True)
        existing = [f for f in os.listdir(scene_dir) if f.endswith(TEXT_EXTENSION)]
        write_text(os.path.join(scene_dir, f"scene_{len(existing) + 1}{TEXT_EXTENSION}"), scene_content)
        return jsonify({"scene_content": scene_content})

    scenes = []
    if os.path.exists(scene_dir):
        files = sorted(
            (f for f in os.listdir(scene_dir) if f.endswith(TEXT_EXTENSION)), key=_scene_number
        )
        for filename in files:
            number = _scene_number(filename)
            content = read_text(os.path.join(scene_dir, filename), strip=False)
            first = content.split("\n")[0] if content else ""
            title = (first[:30] + "...") if len(first) > 30 else (first or f"Scene {number}")
            scenes.append({"number": number, "title": title, "content": content})
    return render_template("scene.html", chapter=chapter_data, scenes=scenes)


# ---------------------------------------------------------------- action beats

@bp.route("/save_action_beats/<int:chapter_number>", methods=["POST"])
def save_action_beats(chapter_number):
    write_text(
        paths().chapter_file(chapter_number, "action_beats"),
        request.form.get("action_beats_content", "").strip(),
    )
    return jsonify({"success": True})


@bp.route("/action_beats_chat/<int:chapter_number>", methods=["GET"])
def action_beats_chat(chapter_number):
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return render_template("error.html", message=f"Chapter {chapter_number} not found")
    return render_template(
        "action_beats_chat.html",
        chapter=chapter_data,
        action_beats_content=get_action_beats(chapter_number),
        chapters=chapters,
    )


@bp.route("/action_beats_chat_stream/<int:chapter_number>", methods=["POST"])
def action_beats_chat_stream(chapter_number):
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return _not_found_json(chapter_number)
    data = request.json or {}
    world_theme = get_world_theme()
    agents = make_agents(chapters)
    agents.create_agents(world_theme, len(chapters) if chapters else 1)
    return stream_llm(agents.generate_chat_response_action_beats_stream(
        data.get("chat_history", []),
        chapter_data.get("prompt", ""),
        world_theme,
        get_characters(),
        data.get("message", ""),
    ))


@bp.route("/finalize_action_beats_stream/<int:chapter_number>", methods=["POST"])
def finalize_action_beats_stream(chapter_number):
    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return _not_found_json(chapter_number)
    data = request.json or {}
    world_theme = get_world_theme()
    agents = make_agents(chapters)
    agents.create_agents(world_theme, len(chapters) if chapters else 1)
    beats_path = paths().chapter_file(chapter_number, "action_beats")
    return stream_llm(
        agents.generate_final_action_beats_stream(
            data.get("chat_history", []),
            chapter_data.get("prompt", ""),
            world_theme,
            get_characters(),
            data.get("num_beats", 12),
        ),
        lambda text: write_text(beats_path, text),
    )


# ---------------------------------------------------------------- research

@bp.route("/research_brief/<int:chapter_number>", methods=["POST"])
def research_brief(chapter_number):
    """Generate a research brief for a chapter using SearXNG web search."""
    cfg = _load_config_file()
    host = (cfg.get("searxng_host") or "").strip()
    if not cfg.get("research_agent_enabled", False):
        return jsonify({"error": "Research agent is disabled. Enable it in Configuration."}), 400
    if not host:
        return jsonify({"error": "SearXNG host not configured. Set it in Configuration."}), 400

    chapters = get_chapters()
    chapter_data = find_chapter(chapters, chapter_number)
    if not chapter_data:
        return jsonify({"error": f"Chapter {chapter_number} not found"}), 404

    world_theme = get_world_theme()
    characters = get_characters()
    agents = make_agents(chapters)
    agents.create_agents(world_theme, len(chapters) if chapters else 1)

    story_so_far = drain(previous_context_stream(agents, chapters, chapter_number, refresh=False))
    try:
        results = agents.fetch_research_results(
            host, chapter_data["title"], chapter_data.get("prompt", ""), world_theme, characters,
            story_so_far, engines=research_engines(),
        )
    except Exception as e:
        return jsonify({"error": f"Failed to fetch search results from SearXNG: {e}"}), 502
    previous_brief = read_text(paths().chapter_file(chapter_number - 1, "research_brief")) \
        if chapter_number > 1 else ""
    try:
        brief = agents.generate_research_brief(
            chapter_data["title"], chapter_data.get("prompt", ""), world_theme, characters, results,
            story_so_far=story_so_far, previous_brief=previous_brief,
        )
    except Exception as e:
        return jsonify({"error": f"Failed to generate research brief: {e}"}), 500

    write_text(paths().chapter_file(chapter_number, "research_brief"), brief)
    return jsonify({
        "success": True,
        "research_brief": brief,
        "search_results_count": len(results) if results else 0,
        "queries_used": getattr(agents, "_last_queries", []),
    })


# ---------------------------------------------------------------- JSON API

@bp.route("/api/chapters", methods=["GET"])
def api_chapters():
    return jsonify(get_chapters())


@bp.route("/api/paginated_chapters", methods=["GET"])
def api_paginated_chapters():
    data = get_paginated_chapters(
        request.args.get("page", 1, type=int), request.args.get("per_page", 10, type=int)
    )
    data.pop("per_page", None)
    return jsonify(data)


@bp.route("/api/chapter/<int:chapter_number>", methods=["GET"])
def api_chapter(chapter_number):
    chapter_data = find_chapter(get_chapters(), chapter_number)
    if not chapter_data:
        return _not_found_json(chapter_number)
    return jsonify(chapter_data)
