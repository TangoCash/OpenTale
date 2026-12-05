"""Configuration for the book generation system"""

import json
import os
from typing import Dict

CONFIG_FILE = "config.json"

# Languages offered in the UI. Any other language name typed by the user also works:
# the prompts only need the name. "code" sets the spell-check language of the exported
# .docx; "chapter" is the word used for chapter headings in that language.
SUPPORTED_LANGUAGES = {
    "English": {"label": "English", "code": "en-US", "chapter": "Chapter", "subtitle": "A novel in {n} chapters", "contents": "Contents"},
    "German": {"label": "German (Deutsch)", "code": "de-DE", "chapter": "Kapitel", "subtitle": "Ein Roman in {n} Kapiteln", "contents": "Inhalt"},
    "French": {"label": "French (Français)", "code": "fr-FR", "chapter": "Chapitre", "subtitle": "Un roman en {n} chapitres", "contents": "Table des matières"},
    "Spanish": {"label": "Spanish (Español)", "code": "es-ES", "chapter": "Capítulo", "subtitle": "Una novela en {n} capítulos", "contents": "Índice"},
    "Italian": {"label": "Italian (Italiano)", "code": "it-IT", "chapter": "Capitolo", "subtitle": "Un romanzo in {n} capitoli", "contents": "Indice"},
    "Portuguese": {"label": "Portuguese (Português)", "code": "pt-PT", "chapter": "Capítulo", "subtitle": "Um romance em {n} capítulos", "contents": "Índice"},
    "Dutch": {"label": "Dutch (Nederlands)", "code": "nl-NL", "chapter": "Hoofdstuk", "subtitle": "Een roman in {n} hoofdstukken", "contents": "Inhoud"},
}
DEFAULT_CONFIG = {
    "model": "google/gemini-2.5-flash",
    "base_url": "http://127.0.0.1:1234/v1",
    "api_key": "",
    "temperature": 0.7,
    "top_p": 1.0,
    "seed": 42,
    "timeout": 1000,
    "max_tokens": 10000,
    # Context window the model is loaded with, in tokens (LM Studio: "Context Length").
    # Long inputs (e.g. the continuity check) are split to fit. 0 = no limit known.
    "context_size": 32768,
    "language": "English",
    "debug": False,
    "searxng_host": "",
    "searxng_engines": "",
    "research_agent_enabled": False,
    # Summarise finished chapters (story bible) and give the writer, the review and the
    # continuity check the story so far. Costs one model call per changed chapter.
    "story_notes_enabled": True,
    # Interface language: "en" or "de"
    "ui_language": "en",
}


def _load_config_file() -> Dict:
    """Load configuration from config.json, returning defaults if missing."""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            # Merge with defaults so any missing keys get a default value
            merged = {**DEFAULT_CONFIG, **cfg}
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return dict(DEFAULT_CONFIG)


def save_config(config: Dict):
    """Persist configuration to config.json."""
    # Merge so we keep any keys that may have been added in later versions
    merged = {**DEFAULT_CONFIG, **config}
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2)


def get_config() -> Dict:
    """Get the configuration for the agents from config.json."""

    cfg = _load_config_file()

    # Basic config for local LLM
    config_list = [
        {
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "api_key": cfg.get("api_key"),
        }
    ]

    # Common configuration for all agents
    agent_config = {
        "seed": int(cfg.get("seed", DEFAULT_CONFIG["seed"])),
        "temperature": float(cfg.get("temperature", DEFAULT_CONFIG["temperature"])),
        "top_p": float(cfg.get("top_p", DEFAULT_CONFIG["top_p"])),
        "config_list": config_list,
        "timeout": int(cfg.get("timeout", DEFAULT_CONFIG["timeout"])),
        "cache_seed": None,
        "max_tokens": int(cfg.get("max_tokens", DEFAULT_CONFIG["max_tokens"])),
        "context_size": int(cfg.get("context_size") or 0),
    }

    return agent_config


def default_language() -> str:
    """The default book language from config.json (used when a book sets none)."""
    return (_load_config_file().get("language") or "English").strip() or "English"


def language_info(language: str) -> Dict:
    """Locale code and chapter word for a language; English values for unknown ones."""
    for name, info in SUPPORTED_LANGUAGES.items():
        if name.lower() == (language or "").strip().lower():
            return info
    english = SUPPORTED_LANGUAGES["English"]
    return {**english, "label": language, "code": None}


def chapter_words() -> list:
    """Every known word for "Chapter", used by the outline parser."""
    return sorted({info["chapter"] for info in SUPPORTED_LANGUAGES.values()})


def debug_enabled() -> bool:
    """Debug mode is on when config.json says so or the DEBUG env var is set."""
    env = os.getenv("DEBUG", "").lower() in ("true", "1", "t")
    return env or str(_load_config_file().get("debug", False)).lower() in ("true", "1", "t")
