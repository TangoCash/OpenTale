"""Synopsis, world, characters and outline: the planning steps before chapters."""

import re

from flask import Blueprint, jsonify, render_template, request

from parsers import parse_outline_to_chapters
from project import paths
from routes.common import make_agents, requires
from config import SUPPORTED_LANGUAGES, default_language
from storage import (
    POINTS_OF_VIEW,
    TENSES,
    get_book_style,
    get_chapters,
    get_characters,
    get_settings,
    get_synopsis,
    get_world_theme,
    read_text,
    save_chapters_index,
    save_settings,
    write_json,
    write_text,
)
from streaming import stream_llm

bp = Blueprint("planning", __name__)


def _remember_topic(topic: str):
    if topic:
        settings = get_settings()
        settings["topic"] = topic
        save_settings(settings)


def _save_to(path: str, transform=lambda text: text.strip()):
    """on_complete callback that writes the streamed text to path (fixed now, not later)."""

    def on_complete(text):
        write_text(path, transform(text))

    return on_complete


def _collapse_newlines(text: str) -> str:
    return re.sub(r"\n+", "\n", text.strip())


# ---------------------------------------------------------------- synopsis

@bp.route("/synopsis", methods=["GET"])
@requires("config")
def synopsis():
    return render_template(
        "synopsis.html",
        synopsis=get_synopsis(),
        topic=get_settings().get("topic", ""),
        chapters=get_chapters(),
    )


@bp.route("/synopsis_chat_stream", methods=["POST"])
def synopsis_chat_stream():
    data = request.json or {}
    topic = data.get("topic", "")
    _remember_topic(topic)
    agents = make_agents()
    agents.create_agents(topic, 0)
    return stream_llm(agents.generate_chat_response_synopsis_stream(
        data.get("chat_history", []), topic, data.get("message", "")
    ))


@bp.route("/finalize_synopsis_stream", methods=["POST"])
def finalize_synopsis_stream():
    data = request.json or {}
    chat_history = data.get("chat_history", [])
    topic = data.get("topic", "")
    if not chat_history:
        return jsonify({
            "error": "Chat history is empty. Please chat with the AI first to build your synopsis."
        }), 400
    agents = make_agents()
    agents.create_agents(topic, 0)
    return stream_llm(
        agents.generate_final_synopsis_stream(chat_history, topic),
        _save_to(paths().synopsis_file, _collapse_newlines),
    )


@bp.route("/save_synopsis", methods=["POST"])
def save_synopsis():
    write_text(paths().synopsis_file, request.form.get("synopsis", ""))
    return jsonify({"success": True})


# ---------------------------------------------------------------- world

@bp.route("/world", methods=["GET"])
@requires("synopsis")
def world():
    return render_template(
        "world.html",
        world_theme=get_world_theme(),
        topic=get_settings().get("topic", ""),
        chapters=get_chapters(),
    )


@bp.route("/world_chat", methods=["POST"])
def world_chat():
    data = request.json or {}
    topic = data.get("topic", "")
    _remember_topic(topic)
    agents = make_agents()
    agents.create_agents(topic, 0)
    reply = agents.generate_chat_response_world(
        data.get("chat_history", []), topic, data.get("message", "")
    )
    return jsonify({"message": reply.strip()})


@bp.route("/world_chat_stream", methods=["POST"])
def world_chat_stream():
    data = request.json or {}
    topic = data.get("topic", "")
    _remember_topic(topic)
    agents = make_agents()
    agents.create_agents(topic, 0)
    return stream_llm(agents.generate_chat_response_world_stream(
        data.get("chat_history", []), topic, data.get("message", ""), synopsis=get_synopsis()
    ))


@bp.route("/finalize_world", methods=["POST"])
def finalize_world():
    data = request.json or {}
    topic = data.get("topic", "")
    agents = make_agents()
    agents.create_agents(topic, 0)
    world_theme = _collapse_newlines(agents.generate_final_world(data.get("chat_history", []), topic))
    write_text(paths().world_file, world_theme)
    return jsonify({"world_theme": world_theme})


@bp.route("/finalize_world_stream", methods=["POST"])
def finalize_world_stream():
    data = request.json or {}
    topic = data.get("topic", "")
    agents = make_agents()
    agents.create_agents(topic, 0)
    return stream_llm(
        agents.generate_final_world_stream(data.get("chat_history", []), topic, synopsis=get_synopsis()),
        _save_to(paths().world_file, _collapse_newlines),
    )


@bp.route("/save_world", methods=["POST"])
def save_world():
    write_text(paths().world_file, request.form.get("world_theme", ""))
    return jsonify({"success": True})


# ---------------------------------------------------------------- characters

@bp.route("/characters", methods=["GET"])
@requires("synopsis")
def characters():
    return render_template(
        "characters.html",
        characters=get_characters(),
        world_theme=get_world_theme(),
        synopsis=get_synopsis(),
        num_characters=get_settings().get("num_characters", 3),
        chapters=get_chapters(),
    )


_NO_WORLD = {"error": "World theme not found. Please complete world building first."}


@bp.route("/characters_chat", methods=["POST"])
def characters_chat():
    data = request.json or {}
    world_theme = get_world_theme()
    if not world_theme:
        return jsonify(_NO_WORLD)
    agents = make_agents()
    agents.create_agents(world_theme, 0)
    reply = agents.generate_chat_response_characters(
        data.get("chat_history", []), world_theme, data.get("message", "")
    )
    return jsonify({"message": reply.strip()})


@bp.route("/characters_chat_stream", methods=["POST"])
def characters_chat_stream():
    data = request.json or {}
    world_theme = get_world_theme()
    if not world_theme:
        return jsonify(_NO_WORLD)
    agents = make_agents()
    agents.create_agents(world_theme, 0)
    return stream_llm(agents.generate_chat_response_characters_stream(
        data.get("chat_history", []), world_theme, data.get("message", ""), synopsis=get_synopsis()
    ))


@bp.route("/finalize_characters_stream", methods=["POST"])
def finalize_characters_stream():
    data = request.json or {}
    world_theme = get_world_theme()
    if not world_theme:
        return jsonify(_NO_WORLD)
    agents = make_agents()
    agents.create_agents(world_theme, 0)
    return stream_llm(
        agents.generate_final_characters_stream(
            data.get("chat_history", []), world_theme, data.get("num_characters", 3),
            synopsis=get_synopsis(),
        ),
        _save_to(paths().characters_file),
    )


@bp.route("/regenerate_character", methods=["POST"])
def regenerate_character():
    """Rewrite one character profile, or create a new one when no profile is given."""
    data = request.json or {}
    agents = make_agents()
    agents.create_agents(get_world_theme(), 0)
    profile = agents.regenerate_character(
        profile=data.get("profile", ""),
        other_characters=data.get("others", ""),
        synopsis=get_synopsis(),
        world=get_world_theme(),
        instruction=data.get("instruction", ""),
    )
    if not profile.strip():
        return jsonify({"success": False, "error": "The model returned no profile."}), 502
    return jsonify({"success": True, "profile": profile})


@bp.route("/save_characters", methods=["POST"])
def save_characters():
    write_text(paths().characters_file, request.form.get("characters", ""))
    return jsonify({"success": True})


# ---------------------------------------------------------------- language & narration

@bp.route("/style", methods=["GET"])
def style():
    """Language of the book, point of view and tense: decided once, between outline and chapters."""
    return render_template(
        "style.html",
        languages=SUPPORTED_LANGUAGES,
        book_language=get_settings().get("language", ""),
        default_language=default_language(),
        style=get_book_style(),
        points_of_view=POINTS_OF_VIEW,
        tenses=TENSES,
    )


@bp.route("/save_style", methods=["POST"])
def save_style():
    data = request.json or {}
    pov, tense = data.get("point_of_view"), data.get("tense")
    if pov not in POINTS_OF_VIEW or tense not in TENSES:
        return jsonify({"success": False, "error": "Unknown point of view or tense"}), 400
    settings = get_settings()
    settings["language"] = (data.get("language") or "").strip()
    settings["point_of_view"] = pov
    settings["tense"] = tense
    save_settings(settings)
    return jsonify({"success": True})


# ---------------------------------------------------------------- outline

@bp.route("/outline", methods=["GET", "POST"])
@requires("synopsis", "world", "characters")
def outline():
    p = paths()
    return render_template(
        "outline.html",
        world_theme=read_text(p.world_file, strip=False),
        characters=read_text(p.characters_file, strip=False),
        synopsis=read_text(p.synopsis_file, strip=False),
        outline=read_text(p.outline_file, strip=False),
        chapters=get_chapters(),
        num_chapters=get_settings().get("num_chapters", 20),
    )


_NO_PLANNING = {
    "error": "World theme, characters, or synopsis not found. Please complete previous steps first."
}


def _planning_inputs():
    return get_world_theme(), get_characters(), get_synopsis()


@bp.route("/outline_chat", methods=["POST"])
def outline_chat():
    data = request.json or {}
    world_theme, characters, synopsis = _planning_inputs()
    if not (world_theme and characters and synopsis):
        return jsonify(_NO_PLANNING)
    agents = make_agents()
    agents.create_agents(world_theme, data.get("num_chapters", 10))
    reply = agents.generate_chat_response_outline(
        data.get("chat_history", []), world_theme, characters, synopsis, data.get("message", "")
    )
    return jsonify({"message": reply.strip()})


@bp.route("/outline_chat_stream", methods=["POST"])
def outline_chat_stream():
    data = request.json or {}
    world_theme, characters, synopsis = _planning_inputs()
    if not (world_theme and characters and synopsis):
        return jsonify(_NO_PLANNING)
    agents = make_agents()
    agents.create_agents(world_theme, data.get("num_chapters", 10))
    return stream_llm(agents.generate_chat_response_outline_stream(
        data.get("chat_history", []), world_theme, characters, synopsis, data.get("message", "")
    ))


@bp.route("/finalize_outline_stream", methods=["POST"])
def finalize_outline_stream():
    data = request.json or {}
    num_chapters = data.get("num_chapters", 10)
    world_theme, characters, synopsis = _planning_inputs()
    if not (world_theme and characters and synopsis):
        return jsonify(_NO_PLANNING)
    agents = make_agents()
    agents.create_agents(world_theme, num_chapters)
    p = paths()

    def on_complete(text):
        outline_content = text.strip()
        write_text(p.outline_file, outline_content)
        chapters, warning = parse_outline_to_chapters(outline_content, num_chapters)
        write_json(p.outline_json_file, chapters)
        write_json(p.chapters_json_file, chapters)
        return {"warning": warning} if warning else None

    return stream_llm(
        agents.generate_final_outline_stream(
            data.get("chat_history", []), world_theme, characters, synopsis, num_chapters
        ),
        on_complete,
    )


def _store_chapters_from_outline(outline_content: str):
    num_chapters = int(request.form.get("num_chapters", 10))
    chapters, warning = parse_outline_to_chapters(outline_content, num_chapters)
    save_chapters_index(chapters)
    return jsonify({"success": True, "num_chapters": len(chapters), "warning": warning})


@bp.route("/generate_chapters", methods=["POST"])
def generate_chapters():
    """Build the chapter list from the saved outline."""
    outline_content = read_text(paths().outline_file, strip=False)
    if not outline_content:
        return jsonify({"error": "Outline not found. Please create an outline first."})
    return _store_chapters_from_outline(outline_content)


@bp.route("/save_outline", methods=["POST"])
def save_outline():
    """Save the edited outline and rebuild the chapter list."""
    outline_content = request.form.get("outline", "")
    write_text(paths().outline_file, outline_content)
    return _store_chapters_from_outline(outline_content)
