import json
import os

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

import prompts
from project import validate_project_name


@pytest.mark.parametrize("name", ["default", "My Book", "märchen_2", "sci-fi novel"])
def test_valid_project_names(name):
    assert validate_project_name(f"  {name} ") == name


@pytest.mark.parametrize(
    "name",
    ["", "   ", ".hidden", "..", "../escape", "a/../../x", "a\\b", "C:\\temp", "/abs", "x" * 65, "__pycache__"],
)
def test_invalid_project_names(name):
    with pytest.raises(ValueError):
        validate_project_name(name)


def test_language_directive_is_empty_for_english():
    assert prompts.language_directive("English") == ""
    assert prompts.language_directive("") == ""
    d = prompts.language_directive("German")
    assert "German" in d and "Chapter 1:" in d


def _agents(language, debug=False):
    from agents import BookAgents
    from config import get_config, save_config

    save_config({"api_key": "test", "debug": debug})
    cfg = get_config()
    a = BookAgents(cfg, language=language)
    a.create_agents("premise", 3)
    return a


def test_localize_adds_directive_to_first_system_message_only():
    a = _agents("German")
    out = a._localize([SystemMessage(content="SYS"), SystemMessage(content="CTX"), HumanMessage(content="hi")])
    assert out[0].content.startswith("SYS") and "German" in out[0].content
    assert out[1].content == "CTX"
    assert isinstance(a._localize([HumanMessage(content="hi")])[0], SystemMessage)


def test_localize_leaves_english_unchanged():
    a = _agents("English")
    msgs = [SystemMessage(content="SYS"), HumanMessage(content="hi")]
    assert a._localize(msgs) == msgs


def test_language_defaults_to_config():
    from agents import BookAgents
    from config import get_config, save_config

    save_config({"api_key": "test", "language": "French"})
    assert BookAgents(get_config()).language == "French"


def test_debug_files_include_language_directive():
    from agents import PROMPT_DEBUGGING_DIR

    a = _agents("German", debug=True)
    assert a.debug  # config.json "debug" now switches prompt logging on
    a._save_debug_messages(
        [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}], "writer", "request"
    )
    with open(os.path.join(PROMPT_DEBUGGING_DIR, "writer_request_system.txt"), encoding="utf-8") as f:
        assert "Output Language" in f.read()
