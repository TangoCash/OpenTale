"""Interface language (English or German).

Templates call t("English text"); scripts call t("English text") with the strings of
the current language in window.I18N. The English text is the key, so a missing
translation simply shows English. Translations live in locales/<code>.json.
The interface language is the "ui_language" setting in config.json ("en" or "de").
"""

import json
import os
from functools import lru_cache

from config import _load_config_file

UI_LANGUAGES = {"en": "English", "de": "Deutsch"}
LOCALES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    path = os.path.join(LOCALES_DIR, f"{lang}.json")
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def ui_language() -> str:
    lang = (_load_config_file().get("ui_language") or "en").lower()
    return lang if lang in UI_LANGUAGES else "en"


def translations(lang: str = None) -> dict:
    lang = lang or ui_language()
    return {} if lang == "en" else _load(lang)


def t(text: str) -> str:
    """Translate an interface string into the current interface language."""
    return translations().get(text, text)
