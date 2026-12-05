"""Tests for background jobs, chapter history, context budgets, the story bible,
exports and the German interface. No model is called: agent methods are stubbed."""

import io
import json
import os
import threading
import time
import zipfile

import pytest

from config import save_config


@pytest.fixture(autouse=True)
def config_file():
    save_config({"api_key": "test", "language": "English", "context_size": 0})


BASE = os.path.join("book_output", "default")


def _sse_events(response):
    body = response.get_data(as_text=True)
    return [json.loads(chunk[len("data: "):]) for chunk in body.split("\n\n") if chunk.startswith("data: ")]


def _write_chapter(n, text, title="T", min_words=None):
    os.makedirs(os.path.join(BASE, "chapters"), exist_ok=True)
    chapters_json = os.path.join(BASE, "chapters.json")
    chapters = json.load(open(chapters_json, encoding="utf-8")) if os.path.exists(chapters_json) else []
    chapters = [c for c in chapters if c["chapter_number"] != n]
    chapters.append({"chapter_number": n, "title": title, "prompt": "p"})
    json.dump(sorted(chapters, key=lambda c: c["chapter_number"]), open(chapters_json, "w", encoding="utf-8"))
    with open(os.path.join(BASE, "chapters", f"chapter_{n}.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def _chunk(text):
    return type("Chunk", (), {"content": text})()


# ---------------------------------------------------------------- background jobs


def test_job_keeps_running_without_a_reader_and_saves(client):
    from streaming import get_job, run_job

    release = threading.Event()
    saved = {}

    def payloads():
        yield {"content": "Hello "}
        release.wait(5)
        yield {"content": "world"}

    with client.application.test_request_context("/"):
        job = run_job(payloads(), lambda text: saved.setdefault("text", text), label="Test")
    # Nobody reads the stream (the tab was closed); the job still finishes and saves.
    release.set()
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.02)
    assert job.status == "done" and saved["text"] == "Hello world"
    assert get_job(job.id) is job
    assert any(j["id"] == job.id for j in client.get("/jobs").get_json())
    # A page can re-attach and replay everything from the start
    events = _sse_events(client.get(f"/jobs/{job.id}/stream?from=0"))
    assert [e.get("content") for e in events if "content" in e][-1] == "[DONE]"


def test_job_cancel_saves_nothing(client):
    from streaming import run_job

    started = threading.Event()
    saved = []

    def payloads():
        yield {"content": "part"}
        started.set()
        for _ in range(500):
            time.sleep(0.01)
            yield {"content": "."}

    with client.application.test_request_context("/"):
        job = run_job(payloads(), saved.append)
    started.wait(5)
    assert client.post(f"/jobs/{job.id}/cancel").get_json()["success"]
    for _ in range(200):
        if job.status != "running":
            break
        time.sleep(0.02)
    assert job.status == "cancelled" and saved == []
    assert client.post("/jobs/unknown/cancel").status_code == 404


# ---------------------------------------------------------------- chapter history


def test_overwriting_a_chapter_keeps_a_version_and_restore_works(client):
    _write_chapter(1, "First version.")
    client.post("/save_chapter/1", data={"chapter_content": "Second version."})
    versions = client.get("/chapter_history/1").get_json()
    assert len(versions) == 1 and versions[0]["preview"].startswith("First version")

    content = client.get(f"/chapter_history/1/{versions[0]['id']}").get_json()["content"]
    assert content == "First version."
    r = client.post("/chapter_restore/1", json={"kind": "", "version_id": versions[0]["id"]}).get_json()
    assert r["success"]
    with open(os.path.join(BASE, "chapters", "chapter_1.txt"), encoding="utf-8") as f:
        assert f.read() == "First version."
    # The replaced text is in the history too
    assert len(client.get("/chapter_history/1").get_json()) == 2
    # Ids are validated: no path tricks
    assert client.get("/chapter_history/1/..%2F..%2Fconfig").status_code == 404
    assert client.get("/chapter_history/1?kind=notes").status_code == 400


def test_history_is_limited(client):
    from storage import HISTORY_KEEP, list_versions, write_text

    _write_chapter(2, "v0")
    with client.application.app_context():
        from project import paths

        path = paths().chapter_file(2)
        for i in range(HISTORY_KEEP + 5):
            write_text(path, f"v{i + 1}")
        assert len(list_versions(2, "")) == HISTORY_KEEP


# ---------------------------------------------------------------- context budget


def test_batch_chapters_fits_budget_with_overlap():
    from budget import batch_chapters, take_within

    sizes = [(1, 40), (2, 40), (3, 40), (4, 40)]
    assert batch_chapters(sizes, 0) == [[1, 2, 3, 4]]
    batches = batch_chapters(sizes, 100)
    assert all(sum(dict(sizes)[n] for n in b) <= 100 for b in batches)
    assert batches[0][0] == 1 and batches[-1][-1] == 4
    assert batches[1][0] == batches[0][-1]  # overlap by one chapter
    assert batch_chapters([(1, 500)], 100) == [[1]]
    assert take_within(sizes, 90) == [1, 2]


def test_too_long_prompt_raises_and_lm_studio_error_is_explained():
    from agents import BookAgents, ContextTooLongError
    from config import get_config
    from langchain_core.messages import HumanMessage
    from streaming import error_message

    cfg = get_config()
    cfg["context_size"] = 2048
    agents = BookAgents(cfg)
    with pytest.raises(ContextTooLongError) as exc:
        agents._check_size([HumanMessage(content="x" * 50000)])
    assert "Context size" in str(exc.value) or "context" in str(exc.value).lower()

    lm_studio = 'Error code: 400 - {"error": {"type": "exceed_context_size", "n_prompt_tokens": 70930, "n_ctx": 65536}}'
    message = error_message(Exception(lm_studio))
    assert "70,930" in message and "65,536" in message


def test_continuity_check_is_split_with_story_notes(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test", "language": "English", "context_size": 12000, "max_tokens": 2000})
    for n in range(1, 5):
        _write_chapter(n, f"Chapter {n} text. " + "word " * 4000, title=f"C{n}")
    summarised, checked = [], []

    def fake_summary(self, number, title, text, characters=""):
        summarised.append(number)
        return f"SUMMARY: Summary of chapter {number}.\nFACTS:\n- Fact {number}"

    def fake_check(self, characters, world, synopsis, chapters_content, scope_note=""):
        checked.append((chapters_content, scope_note))
        return iter([_chunk("No issues.")])

    monkeypatch.setattr(BookAgents, "summarize_chapter", fake_summary)
    monkeypatch.setattr(BookAgents, "run_continuity_check_stream", fake_check)
    events = _sse_events(client.post("/continuity_check_stream", json={}))

    assert sorted(summarised) == [1, 2, 3, 4]
    assert len(checked) > 1
    last_content, last_note = checked[-1]
    assert "SUMMARIES OF THE OTHER CHAPTERS" in last_note and "Summary of chapter 1" in last_note
    assert "Chapter 1 text" not in last_content
    text = "".join(e.get("content", "") for e in events)
    assert "===== Part 1 of" in text and events[-1] == {"content": "[DONE]"}


# ---------------------------------------------------------------- story bible


def test_parse_summary_answer():
    from story import parse_summary_answer

    summary, facts = parse_summary_answer("**SUMMARY:** Anna leaves.\n\n**FACTS:**\n- Anna: 30 years old")
    assert summary == "Anna leaves." and facts == "- Anna: 30 years old"
    assert parse_summary_answer("Just text") == ("Just text", "")


def test_notes_are_refreshed_when_the_chapter_changes_and_edits_are_kept(client, monkeypatch):
    from agents import BookAgents

    calls = []
    monkeypatch.setattr(BookAgents, "summarize_chapter", lambda self, n, title, text, characters="": calls.append(n) or
                        f"SUMMARY: About {text[:6]}\nFACTS:\n- fact from {text[:6]}")
    _write_chapter(1, "Alpha text.")
    _sse_events(client.post("/story_bible_stream", json={}))
    assert calls == [1]
    _sse_events(client.post("/story_bible_stream", json={}))
    assert calls == [1]  # unchanged chapter: not summarised again

    assert client.post("/story_bible/1", json={"summary": "My own summary.", "facts": "- fact from Alpha "}).get_json()["success"]
    client.post("/save_chapter/1", data={"chapter_content": "Bravo text."})
    html = client.get("/story_bible").get_data(as_text=True)
    assert "Chapter changed" in html

    _sse_events(client.post("/story_bible_stream", json={}))
    with client.application.app_context():
        from story import load_notes

        notes = load_notes(1)
    assert notes["summary"] == "My own summary." and notes["summary_edited"]
    assert notes["facts"] == "- fact from Bravo" and not notes["facts_edited"]


def test_writer_gets_story_so_far(client, monkeypatch):
    from agents import BookAgents

    monkeypatch.setattr(BookAgents, "summarize_chapter",
                        lambda self, n, title, text, characters="": f"SUMMARY: Summary {n}.\nFACTS:\n- Fact {n}")
    prompts_seen = []

    def fake_stream(self, agent_name, prompt):
        prompts_seen.append(prompt)
        return iter([_chunk("New chapter.")])

    monkeypatch.setattr(BookAgents, "generate_content_stream", fake_stream)
    _write_chapter(1, "The first chapter ends here.")
    _write_chapter(2, "")
    events = _sse_events(client.post("/chapter_stream/2", json={"min_words": "2"}))

    assert any(e.get("stage") == "notes" for e in events)
    prompt = prompts_seen[0]
    assert "STORY SO FAR" in prompt and "Summary 1." in prompt and "- Fact 1" in prompt
    assert "The first chapter ends here." in prompt
    with open(os.path.join(BASE, "chapters", "chapter_2.txt"), encoding="utf-8") as f:
        assert f.read() == "New chapter."


def test_story_notes_can_be_switched_off(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test", "language": "English", "story_notes_enabled": False})
    monkeypatch.setattr(BookAgents, "summarize_chapter", lambda *a: pytest.fail("must not summarise"))
    prompts_seen = []
    monkeypatch.setattr(BookAgents, "generate_content_stream",
                        lambda self, a, p: prompts_seen.append(p) or iter([_chunk("x")]))
    _write_chapter(1, "End of one.")
    _write_chapter(2, "")
    _sse_events(client.post("/chapter_stream/2", json={"min_words": "1"}))
    assert "STORY SO FAR" not in prompts_seen[0] and "End of one." in prompts_seen[0]


# ---------------------------------------------------------------- word counts and exports


def test_chapter_list_shows_word_counts(client):
    with open(os.path.join(BASE, "synopsis.txt"), "w", encoding="utf-8") as f:
        f.write("S")
    _write_chapter(1, "one two three", title="A")
    client.post("/save_setting", json={"key": "language", "value": "English"})
    with client.application.app_context():
        from storage import get_chapters

        chapter = get_chapters()[0]
    assert chapter["word_count"] == 3 and chapter["min_words"] == 5000
    html = client.get("/chapters").get_data(as_text=True)
    assert "3 / 5,000 words" in html and "Draft" in html


def test_export_epub_and_markdown(client):
    client.post("/save_setting", json={"key": "language", "value": "German"})
    _write_chapter(1, "Es war *einmal* ein <Test> & mehr.\n\nZweiter Absatz.", title="Anfang")

    r = client.get("/export_book?format=md")
    assert r.status_code == 200 and r.mimetype == "text/markdown"
    md = r.get_data(as_text=True)
    assert "## Kapitel 1: Anfang" in md and "*Ein Roman in 1 Kapiteln*" in md

    r = client.get("/export_book?format=epub")
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.data)) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        opf = z.read("OEBPS/content.opf").decode("utf-8")
        chapter = z.read("OEBPS/chapter_1.xhtml").decode("utf-8")
        nav = z.read("OEBPS/nav.xhtml").decode("utf-8")
    assert "<dc:language>de</dc:language>" in opf
    assert "<em>einmal</em>" in chapter and "&lt;Test&gt; &amp; mehr" in chapter
    assert "Inhalt" in nav and "Kapitel 1: Anfang" in nav
    # Every XHTML file must be well-formed XML
    import xml.dom.minidom

    xml.dom.minidom.parseString(chapter)
    xml.dom.minidom.parseString(nav)

    assert client.get("/export_book?format=pdf").status_code == 400


def test_docx_subtitle_is_localised(client):
    client.post("/save_setting", json={"key": "language", "value": "German"})
    _write_chapter(1, "Text.", title="A")
    with zipfile.ZipFile(io.BytesIO(client.get("/export_book").data)) as z:
        assert "Ein Roman in 1 Kapiteln" in z.read("word/document.xml").decode("utf-8")


# ---------------------------------------------------------------- German interface


def test_german_interface(client):
    save_config({"api_key": "test", "language": "English", "ui_language": "de"})
    for name, text in {"synopsis.txt": "S", "world.txt": "W", "characters.txt": "C", "outline.txt": "Chapter 1: A\nx"}.items():
        with open(os.path.join(BASE, name), "w", encoding="utf-8") as f:
            f.write(text)
    _write_chapter(1, "Prose.", title="A")
    for url in ["/", "/config", "/synopsis", "/world", "/characters", "/outline", "/chapters",
                "/continuity", "/story_bible", "/chapter/1", "/chapter_editor/1", "/scene/1", "/action_beats_chat/1"]:
        r = client.get(url)
        assert r.status_code == 200, url
        html = r.get_data(as_text=True)
        assert '<html lang="de"' in html, url
    html = client.get("/chapter/1").get_data(as_text=True)
    assert 'id="saveChapterBtn">Kapitel speichern<' in html
    assert "Story-Bibel" in client.get("/").get_data(as_text=True)


def test_every_translation_key_is_used_consistently():
    """de.json is valid and has no empty translations."""
    from i18n import _load

    de = _load("de")
    assert len(de) > 300
    assert all(isinstance(v, str) and v.strip() for v in de.values())


# ---------------------------------------------------------------- editor suggestions


def test_parse_variants():
    from parsers import parse_variants

    answer = "Here you go:\n=== VERSION 1 ===\nShort one.\n**=== VERSION 2 ===**\n\"Quoted two.\"\n=== VERSION 3 ===\nShort one.\n"
    assert parse_variants(answer) == ["Short one.", "Quoted two."]  # preamble, quotes, duplicates
    assert parse_variants("Just one text.") == ["Just one text."]
    assert parse_variants("") == []


def test_inline_suggestions(client, monkeypatch):
    from agents import BookAgents

    seen = {}

    def fake_generate(self, agent_name, prompt):
        seen["prompt"] = prompt
        return "=== VERSION 1 ===\nHe ran.\n=== VERSION 2 ===\nHe fled.\n=== VERSION 3 ===\nHe hurried away."

    monkeypatch.setattr(BookAgents, "generate_content", fake_generate)
    r = client.post("/inline_suggestions", json={
        "text": "He ran away very quickly from there.", "action": "shorter", "count": 3,
        "before": "It was dark.", "after": "Then silence.",
    })
    assert r.get_json() == {"suggestions": ["He ran.", "He fled.", "He hurried away."]}
    prompt = seen["prompt"]
    assert "about half the length" in prompt and "in 3 different ways" in prompt
    assert "It was dark." in prompt and "Then silence." in prompt

    r = client.post("/inline_suggestions", json={"text": "x", "action": "custom", "instruction": "In rhyme"})
    assert r.status_code == 200 and "In rhyme" in seen["prompt"]
    assert client.post("/inline_suggestions", json={"text": "x", "action": "nonsense"}).status_code == 400
    assert client.post("/inline_suggestions", json={"text": "", "action": "shorter"}).status_code == 400
    assert client.post("/inline_suggestions", json={"text": "x", "action": "custom"}).status_code == 400


def test_short_chapter_is_extended_to_the_minimum(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test", "language": "English", "story_notes_enabled": False})
    prompts_seen = []

    def fake_stream(self, agent_name, prompt):
        prompts_seen.append(prompt)
        return iter([_chunk(" ".join(["word"] * 40))])

    monkeypatch.setattr(BookAgents, "generate_content_stream", fake_stream)
    _write_chapter(1, "")
    events = _sse_events(client.post("/chapter_stream/1", json={"min_words": "100"}))

    # 40 words, then extended twice: 80 < 90, 120 >= 90
    assert len(prompts_seen) == 3
    assert "has 40 words but must have at least 100" in prompts_seen[1]
    assert sum(1 for e in events if e.get("stage") == "extend") == 2
    with open(os.path.join(BASE, "chapters", "chapter_1.txt"), encoding="utf-8") as f:
        assert len(f.read().split()) == 120


def test_write_all_chapters_writes_only_empty_ones(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test", "language": "English", "story_notes_enabled": False})
    seen = []

    def fake_stream(self, agent_name, prompt):
        seen.append(prompt)
        return iter([_chunk(" ".join(["word"] * 50))])

    monkeypatch.setattr(BookAgents, "generate_content_stream", fake_stream)
    _write_chapter(1, "already written")
    _write_chapter(2, "")
    _write_chapter(3, "")
    events = _sse_events(client.post("/write_all_chapters_stream", json={"min_words": "50"}))

    assert [e["chapter_done"] for e in events if "chapter_done" in e] == [2, 3]
    assert events[-1].get("content") == "[DONE]"
    with open(os.path.join(BASE, "chapters", "chapter_1.txt"), encoding="utf-8") as f:
        assert f.read() == "already written"
    for n in (2, 3):
        with open(os.path.join(BASE, "chapters", f"chapter_{n}.txt"), encoding="utf-8") as f:
            assert len(f.read().split()) == 50
    # Nothing left: a second call is refused
    r = client.post("/write_all_chapters_stream", json={})
    assert r.status_code == 400


def test_book_status_and_progress(client):
    with client.application.app_context():
        from storage import book_status

        empty = book_status()
    assert empty["percent"] == 0 and empty["next_step"] == "synopsis"
    for name in ("synopsis", "world", "characters", "outline"):
        with open(os.path.join(BASE, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write("x")
    _write_chapter(1, "one two")
    _write_chapter(2, "")
    with client.application.app_context():
        from storage import book_status

        status = book_status()
    assert status["planned"] == 4 and status["chapters_written"] == 1
    assert status["next_step"] == "style" and status["next_url"] == "/style"
    assert status["percent"] == 75  # (4 + 1/2) / 6
    client.post("/save_style", json={"point_of_view": "Third-person limited", "tense": "Past tense"})
    with client.application.app_context():
        status = book_status()
    assert status["next_step"] == "chapter" and status["next_url"] == "/chapter/2"
    html = client.get("/").get_data(as_text=True)
    assert "Continue with chapter" in html and "1/2" in html


def test_plain_text_filter():
    from web_app import plain_text

    md = "- **Key Events:**\n  * Jana finds the note\n  2. 1912 was the storm\n## Setting:\nThe harbour"
    assert plain_text(md) == "Jana finds the note 1912 was the storm The harbour"
    assert plain_text("a " * 50, limit=10).endswith("…")


def test_regenerate_character(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test"})
    seen = []

    def fake_generate(self, agent_name, prompt):
        seen.append(prompt)
        return "CHARACTER_PROFILES:\n\n[Jana Hollmann]:\n- Role: detective"

    monkeypatch.setattr(BookAgents, "generate_content", fake_generate)
    r = client.post("/regenerate_character", json={"profile": "[Jana Hollmann]:\n- Role: police", "instruction": "older"})
    data = r.get_json()
    assert data["success"] and data["profile"].startswith("[Jana Hollmann]:")
    assert "CHARACTER TO REWRITE" in seen[0] and "older" in seen[0]


def test_research_query_parsing():
    from agents import BookAgents

    answer = 'Queries:\n1. Nordseeinsel Winter Alltag\n- "lighthouse keeper duties"\n* Polizei Insel\n- lighthouse keeper duties'
    assert BookAgents._parse_queries(answer) == [
        "Nordseeinsel Winter Alltag", "lighthouse keeper duties", "Polizei Insel"]


def test_research_continues_from_previous_chapter(client, monkeypatch):
    from agents import BookAgents

    save_config({"api_key": "test", "language": "English", "story_notes_enabled": False,
                 "research_agent_enabled": True, "searxng_host": "http://searx.invalid",
                 "searxng_engines": "Bing; mojeek ,"})
    seen = {}

    def fake_fetch(self, host, title, outline, world, characters, story_so_far="", engines=""):
        seen["fetch_story"], seen["engines"] = story_so_far, engines
        return [{"title": "T", "url": "u", "content": "c", "engine": "e", "query": "q"}]

    def fake_brief(self, title, outline, world, characters, results, story_so_far="", previous_brief=""):
        seen["brief_story"], seen["previous_brief"] = story_so_far, previous_brief
        return "RESEARCH BRIEF: winter facts"

    def fake_stream(self, agent_name, prompt):
        seen["writer_prompt"] = prompt
        return iter([_chunk("text")])

    monkeypatch.setattr(BookAgents, "fetch_research_results", fake_fetch)
    monkeypatch.setattr(BookAgents, "generate_research_brief", fake_brief)
    monkeypatch.setattr(BookAgents, "generate_content_stream", fake_stream)
    _write_chapter(1, "The storm ended at dawn on the island.")
    _write_chapter(2, "")
    with open(os.path.join(BASE, "chapters", "chapter_1_research_brief.txt"), "w", encoding="utf-8") as f:
        f.write("lighthouse is 40 m high")

    events = _sse_events(client.post("/chapter_stream/2", json={"min_words": "1"}))

    assert any(e.get("stage") == "research" for e in events)
    assert "storm ended at dawn" in seen["fetch_story"] and "storm ended at dawn" in seen["brief_story"]
    assert seen["previous_brief"] == "lighthouse is 40 m high"
    assert seen["engines"] == "bing,mojeek"
    assert "winter facts" in seen["writer_prompt"]
    with open(os.path.join(BASE, "chapters", "chapter_2_research_brief.txt"), encoding="utf-8") as f:
        assert "winter facts" in f.read()


def test_searxng_request_carries_language_and_engines(monkeypatch):
    import json as _json
    from urllib.parse import parse_qs, urlparse

    from agents import BookAgents

    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return _json.dumps({"results": [], "unresponsive_engines": [["brave", "too many requests"]]}).encode()

    def fake_urlopen(req, timeout=0):
        seen["query"] = parse_qs(urlparse(req.full_url).query)
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    BookAgents._search_problems = {}
    BookAgents._searxng_search("http://searx.invalid/", "Leuchtturm", language="de", engines="bing,mojeek")
    assert seen["query"]["language"] == ["de"] and seen["query"]["engines"] == ["bing,mojeek"]
    assert "categories" not in seen["query"]
    assert BookAgents._search_problems == {"brave": "too many requests"}
    BookAgents._searxng_search("http://searx.invalid", "x")
    assert seen["query"]["categories"] == ["general"] and "language" not in seen["query"]


def test_research_filters_story_names_and_unrelated_results():
    from agents import BookAgents

    chars = "CHARACTER_PROFILES:\n\n[Jana Hollmann]:\n- Role: keeper\n"
    world = "WORLD_ELEMENTS:\n\n## Nordhagen\n"
    names = BookAgents._story_names(chars, world)
    assert {"jana", "hollmann", "nordhagen"} <= names
    assert not BookAgents._is_relevant(
        "Tunnel hinter Leuchtturm Beschaffenheit", {"title": "UGG - Vinted", "content": "Seconde main"})
    assert BookAgents._is_relevant(
        "Nordsee Winter Temperatur", {"title": "Klima Nordsee", "content": "Im Winter 3 Grad Temperatur"})


def test_research_reads_infoboxes_and_searches_topics_in_wikipedia(monkeypatch):
    import json as _json
    from urllib.parse import parse_qs, urlparse

    from agents import BookAgents

    calls = []

    class FakeResponse:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return _json.dumps(self.body).encode()

    def fake_urlopen(req, timeout=0):
        q = parse_qs(urlparse(req.full_url).query)
        calls.append((q["q"][0], q.get("engines", [""])[0]))
        if q["q"][0] == "Leuchtturm":
            return FakeResponse({"results": [], "infoboxes": [{
                "infobox": "Leuchtturm", "id": "https://de.wikipedia.org/wiki/Leuchtturm",
                "content": "Als Leuchtturm wird ein Turm bezeichnet, der eine Befeuerung trägt.",
                "engine": "wikipedia"}]})
        if q["q"][0] == "Nebelhorn":
            return FakeResponse({"results": [{"title": "Nebelhorn Shop", "url": "https://shop.invalid",
                                              "content": "Nebelhorn kaufen", "engine": "bing"}]})
        return FakeResponse({"results": []})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    class FakeLLM:
        def invoke(self, msgs):
            class R:
                content = ("Leuchtturm Aufbau Innenraum\nNordsee Nebel Winter\n"
                           "Topic: Leuchtturm\n- Thema: Jana Hollmann\nTopic: Nebelhorn")
            return R()

    agents = BookAgents.__new__(BookAgents)
    agents.llm, agents.debug, agents.language = FakeLLM(), False, "German"
    agents._save_debug_messages = lambda *a, **k: None
    agents._check_size = lambda *a, **k: None
    results = agents.fetch_research_results(
        "http://searx.invalid", "Kapitel 2", "Jana steigt in den Leuchtturm", "",
        "[Jana Hollmann]:\n- Role: keeper\n", engines="bing,mojeek")

    assert agents._last_topics == ["Leuchtturm", "Nebelhorn"]  # the story name is dropped
    engines_by_query = dict(calls)
    assert engines_by_query["Leuchtturm"] == "bing,mojeek,wikipedia"
    assert engines_by_query["Leuchtturm Aufbau Innenraum"] == "bing,mojeek"
    assert len(results) == 1 and results[0]["category"] == "infobox"
    assert results[0]["url"] == "https://de.wikipedia.org/wiki/Leuchtturm"
    assert BookAgents._with_encyclopedia("") == ""


def test_research_names_from_bold_world_headings_and_fallback_topics():
    from agents import BookAgents

    world = ("**Nordhagen Island**\n- Key Features: x\n\n**Leuchtturm von Nordhagen**\n- y\n\n"
             "**Dorf Nordhagen**\n- z\n\n**Hafen**\n- w\n")
    names = BookAgents._story_names("[Hermann Nörte]:\n- Role: keeper\n", world)
    assert "nordhagen" in names and "hermann" in names
    assert "leuchtturm" not in names and "dorf" not in names

    class FakeLLM:
        def invoke(self, msgs):
            class R:
                content = "Tunnelbau Nordhagen Steinplatten\nHafen Nordhagen Signalposten Hermann Nörte"
            return R()

    agents = BookAgents.__new__(BookAgents)
    agents.llm, agents.debug, agents.language = FakeLLM(), False, "German"
    agents._save_debug_messages = lambda *a, **k: None
    agents._check_size = lambda *a, **k: None
    queries = agents._build_research_queries("K", "plan", world, "[Hermann Nörte]:\n- Role: keeper\n")
    # every query had a story name: the names are cut out instead of keeping the queries as they were
    assert queries[:2] == ["Tunnelbau Steinplatten", "Hafen Signalposten"]
    # no Topic lines: topics come from the queries
    assert agents._last_topics == ["Tunnelbau", "Hafen"]


def test_messages_alternate_roles_for_strict_chat_templates():
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    from agents import BookAgents

    msgs = BookAgents._alternate_roles([
        SystemMessage(content="A"), AIMessage(content="hello"), HumanMessage(content="idea"),
        HumanMessage(content="now finalize"), SystemMessage(content="B"),
    ])
    assert [type(m).__name__ for m in msgs] == ["SystemMessage", "HumanMessage", "AIMessage", "HumanMessage"]
    assert msgs[0].content == "A\n\nB"
    assert msgs[3].content == "idea\n\nnow finalize"


def test_context_size_from_openrouter_model_list(monkeypatch):
    import json as _json

    from routes.main import detect_context_length

    seen = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return _json.dumps({"data": [
                {"id": "other/model", "context_length": 8192},
                {"id": "mistralai/ministral-14b", "context_length": 262144},
            ]}).encode()

    def fake_urlopen(req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        seen.append((url, getattr(req, "headers", {})))
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    tokens, detail = detect_context_length("https://openrouter.ai/api/v1", "mistralai/ministral-14b", "sk-or-test")
    assert tokens == 262144 and detail == "reported by the provider"
    # OpenRouter is not asked for LM Studio's /api/v0 endpoint; the key is sent along
    assert [u for u, _ in seen] == ["https://openrouter.ai/api/v1/models"]
    assert seen[0][1].get("Authorization") == "Bearer sk-or-test"
    assert detect_context_length("https://openrouter.ai/api/v1", "unknown/model")[0] is None


def test_wrapped_chat_completion_is_unwrapped(monkeypatch):
    import json as _json

    import httpx

    from agents import _UnwrapDataTransport

    completion = {"id": "x", "object": "chat.completion", "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK."}}]}
    bodies = iter([{"data": completion}, completion, {"data": [1, 2]}])

    def fake_handle(self, request):
        return httpx.Response(200, headers={"content-type": "application/json"},
                              content=_json.dumps(next(bodies)).encode(), request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)
    client = httpx.Client(transport=_UnwrapDataTransport())
    assert client.post("http://x.invalid/chat/completions").json() == completion  # Cline's wrapper removed
    assert client.post("http://x.invalid/chat/completions").json() == completion  # normal answer unchanged
    assert client.get("http://x.invalid/models").json() == {"data": [1, 2]}  # model lists untouched
