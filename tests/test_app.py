"""Route tests with the Flask test client. No model is called: agent methods are stubbed."""

import io
import json
import os
import zipfile

import pytest

from config import save_config


@pytest.fixture(autouse=True)
def config_file():
    save_config({"api_key": "test", "language": "English"})


def _sse_events(response):
    body = response.get_data(as_text=True)
    return [json.loads(chunk[len("data: "):]) for chunk in body.split("\n\n") if chunk.startswith("data: ")]


def test_project_name_validation(client):
    r = client.post("/create_project", json={"project": "../outside"})
    assert r.status_code == 400 and not os.path.exists("outside")
    r = client.post("/set_project", json={"project": "C:\\temp"})
    assert r.status_code == 400
    r = client.post("/create_project", json={"project": "Mein Buch"})
    assert r.get_json()["success"]
    assert os.path.isdir(os.path.join("book_output", "Mein Buch", "chapters"))


def test_book_language_is_per_project(client):
    from storage import book_language

    client.post("/create_project", json={"project": "de_book"})
    client.post("/save_setting", json={"key": "language", "value": "German"})
    with client.application.app_context():
        assert book_language() == "German"
    client.post("/create_project", json={"project": "en_book"})
    with client.application.app_context():
        assert book_language() == "English"  # falls back to the default from config.json


def test_config_page_lists_languages(client):
    html = client.get("/config").get_data(as_text=True)
    assert "German (Deutsch)" in html and 'href="/style"' in html


def test_style_step_sets_language_pov_and_tense(client):
    html = client.get("/style").get_data(as_text=True)
    assert "Language of this book" in html and "Third-person omniscient" in html
    r = client.post("/save_style", json={"language": "German", "point_of_view": "First-person limited",
                                          "tense": "Present tense"})
    assert r.get_json()["success"]
    assert client.post("/save_style", json={"point_of_view": "bogus", "tense": "Past tense"}).status_code == 400
    with client.application.app_context():
        from storage import book_language, get_book_style, get_chapter_settings

        assert book_language() == "German"
        assert get_book_style()["configured"]
        style = get_chapter_settings(7)
    assert style["point_of_view"] == "First-person limited" and style["tense"] == "Present tense"


def test_save_outline_german_and_warning(client):
    r = client.post("/save_outline", data={"outline": "Kapitel 1: Anfang\nText\nKapitel 2: Ende\nText", "num_chapters": 2})
    data = r.get_json()
    assert data["num_chapters"] == 2 and data["warning"] is None
    r = client.post("/save_outline", data={"outline": "no headings", "num_chapters": 3})
    assert "No chapter headings" in r.get_json()["warning"]


def test_stream_error_is_reported_and_nothing_saved(client, monkeypatch):
    from agents import BookAgents

    def failing_stream(self, chat_history, topic):
        def gen():
            yield type("Chunk", (), {"content": "partial "})()
            raise ConnectionError("model offline")
        return gen()

    monkeypatch.setattr(BookAgents, "generate_final_synopsis_stream", failing_stream)
    r = client.post("/finalize_synopsis_stream", json={"chat_history": [{"role": "user", "content": "x"}]})
    events = _sse_events(r)
    assert events[-1]["error"].endswith("ConnectionError: model offline")
    assert not any(e.get("content") == "[DONE]" for e in events)
    assert not os.path.exists(os.path.join("book_output", "default", "synopsis.txt"))


def test_stream_success_saves(client, monkeypatch):
    from agents import BookAgents

    monkeypatch.setattr(
        BookAgents, "generate_final_synopsis_stream",
        lambda self, h, t: iter([type("C", (), {"content": "A\n\n\nB"})()]),
    )
    events = _sse_events(client.post("/finalize_synopsis_stream", json={"chat_history": [{"role": "user", "content": "x"}]}))
    assert events[-1] == {"content": "[DONE]"}
    with open(os.path.join("book_output", "default", "synopsis.txt"), encoding="utf-8") as f:
        assert f.read() == "A\nB"


def _write_chapter(n, text, title="T"):
    base = os.path.join("book_output", "default")
    os.makedirs(os.path.join(base, "chapters"), exist_ok=True)
    chapters_json = os.path.join(base, "chapters.json")
    chapters = json.load(open(chapters_json, encoding="utf-8")) if os.path.exists(chapters_json) else []
    chapters.append({"chapter_number": n, "title": title, "prompt": "p"})
    json.dump(chapters, open(chapters_json, "w", encoding="utf-8"))
    with open(os.path.join(base, "chapters", f"chapter_{n}.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def test_two_fixes_to_one_chapter_both_apply(client):
    _write_chapter(2, "The sky was green. Tom was ten.")
    report = (
        "--- FIX #1 ---\nChapter: 2\nOld Text:\nThe sky was green.\nCorrected Text:\nThe sky was grey.\n"
        "--- FIX #2 ---\nChapter: 2\nOld Text:\nTom was ten.\nCorrected Text:\nTom was twelve.\n"
    )
    data = client.post("/continuity_apply_fixes", json={"fix_report": report}).get_json()
    assert data["applied_count"] == 2, data
    with open(os.path.join("book_output", "default", "chapters", "chapter_2.txt"), encoding="utf-8") as f:
        assert f.read() == "The sky was grey. Tom was twelve."


def test_export_docx_uses_book_language(client):
    client.post("/save_setting", json={"key": "language", "value": "German"})
    _write_chapter(1, "Es war einmal.", title="Anfang")
    r = client.get("/export_book")
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.data)) as z:
        document = z.read("word/document.xml").decode("utf-8")
        styles = z.read("word/styles.xml").decode("utf-8")
    assert "Kapitel 1: Anfang" in document
    assert 'w:val="de-DE"' in styles


def test_every_page_renders(client):
    base = os.path.join("book_output", "default")
    for name, text in {"synopsis.txt": "S", "world.txt": "W", "characters.txt": "C", "outline.txt": "Chapter 1: A\nx"}.items():
        with open(os.path.join(base, name), "w", encoding="utf-8") as f:
            f.write(text)
    _write_chapter(1, "Prose.", title="A")
    for url in ["/", "/config", "/synopsis", "/world", "/characters", "/outline", "/chapters",
                "/continuity", "/chapter/1", "/chapter_editor/1", "/scene/1", "/action_beats_chat/1",
                "/api/chapters", "/api/paginated_chapters", "/api/chapter/1"]:
        r = client.get(url)
        assert r.status_code == 200, (url, r.status_code)
    assert client.get("/chapter/99").status_code == 200  # error page
    assert client.get("/api/chapter/99").status_code == 404


# ---------------------------------------------------------------- continuity fixing

REPORT = """CONTINUITY REPORT:
[Character Name Consistency]: [Severity: HIGH]
- Chapters: 2
- Issue: Mara is called Mira.
- Evidence: Chapter 2: "Mira smiled at the sea."
- Recommendation: Use Mara.

[Plot Contradictions]: [Severity: LOW]
- Chapters: 1
- Issue: Something unfixable.
- Recommendation: n/a
"""


def _fix_block(chapter, old, new):
    return f"--- FIX #1 ---\nChapter: {chapter}\nOld Text:\n{old}\nCorrected Text:\n{new}\nFIXING COMPLETE: 1 issues resolved."


def test_fix_stream_validates_and_retries(client, monkeypatch):
    from agents import BookAgents

    _write_chapter(1, "Opening.", title="One")
    _write_chapter(2, "Mira smiled at the sea. The gulls cried.", title="Two")
    calls = []

    def fake_fix(self, issue_text, chapters_content, characters, world, synopsis, feedback=""):
        calls.append((issue_text.split("\n")[0], feedback))
        if "Name" in issue_text:
            if not feedback:  # first answer paraphrases -> not found -> retry with feedback
                return _fix_block(2, "Mira grinned at the ocean.", "Mara grinned at the ocean.")
            return _fix_block(1, "Mira smiled at the sea.", "Mara smiled at the sea.")  # wrong chapter number
        return "--- FIX #1 ---\nChapter: 1\nOld Text:\nUNABLE TO FIX\nCorrected Text:\nUNABLE TO FIX: needs a new scene\n"

    monkeypatch.setattr(BookAgents, "fix_continuity_issue", fake_fix)
    events = _sse_events(client.post("/continuity_fix_stream", json={"continuity_report": REPORT}))
    fixes = [e["fix"] for e in events if "fix" in e]

    assert events[1] == {"issues_total": 2}
    assert len(calls) == 3 and "not found" in calls[1][1]  # one retry, with feedback
    ready, unable = fixes
    assert ready["status"] == "ready" and ready["chapter"] == 2  # chapter corrected to where it was found
    assert ready["old"] == "Mira smiled at the sea." and ready["severity"] == "HIGH"
    assert unable["status"] == "unable" and "new scene" in unable["reason"]
    assert events[-1] == {"content": "[DONE]"}


def test_apply_selected_fixes_to_reviewed_version_and_draft(client):
    _write_chapter(3, "The door was “blue”. Rain fell.", title="Three")
    base = os.path.join("book_output", "default", "chapters")
    with open(os.path.join(base, "chapter_3_editor.txt"), "w", encoding="utf-8") as f:
        f.write("The door was “blue”. Rain fell softly.")

    r = client.post("/continuity_apply_fixes", json={"fixes": [
        {"chapter": 3, "old": 'The door was "blue".', "new": "The door was “red”."},
        {"chapter": 3, "old": "Text that does not exist.", "new": "x"},
    ]}).get_json()

    assert r["applied_count"] == 1
    assert r["results"][0]["applied"] and not r["results"][1]["applied"]
    with open(os.path.join(base, "chapter_3_editor.txt"), encoding="utf-8") as f:
        assert f.read() == "The door was “red”. Rain fell softly."  # the version in the book
    with open(os.path.join(base, "chapter_3.txt"), encoding="utf-8") as f:
        assert f.read() == "The door was “red”. Rain fell."  # draft kept in step


def test_continuity_check_reads_reviewed_version(client, monkeypatch):
    from agents import BookAgents

    _write_chapter(1, "DRAFT TEXT", title="One")
    with open(os.path.join("book_output", "default", "chapters", "chapter_1_editor.txt"), "w", encoding="utf-8") as f:
        f.write("REVIEWED TEXT")
    seen = {}

    def fake_check(self, characters, world, synopsis, chapters_content):
        seen["text"] = chapters_content
        return iter([])

    monkeypatch.setattr(BookAgents, "run_continuity_check_stream", fake_check)
    client.post("/continuity_check_stream", json={}).get_data()
    assert "REVIEWED TEXT" in seen["text"] and "DRAFT TEXT" not in seen["text"]
