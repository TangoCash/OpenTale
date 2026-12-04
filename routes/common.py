"""Helpers shared by the route modules."""

import os
from functools import wraps

from flask import flash, redirect

from agents import BookAgents
from config import CONFIG_FILE, get_config
from project import paths
from storage import book_language


def make_agents(outline=None) -> BookAgents:
    """A BookAgents instance using the current config and the current book's language."""
    return BookAgents(get_config(), outline, language=book_language())


def fmt_user(prompt_template, **kwargs) -> str:
    """Invoke a ChatPromptTemplate and return the first (user) message content."""
    msgs = prompt_template.invoke(kwargs)
    return msgs.messages[0].content if msgs.messages else ""


_REQUIREMENTS = {
    "config": (lambda: os.path.exists(CONFIG_FILE), "You need to create a config first.", "/config"),
    "synopsis": (lambda: os.path.exists(paths().synopsis_file), "You need to create a synopsis first.", "/synopsis"),
    "world": (lambda: os.path.exists(paths().world_file), "You need to create a world setting first.", "/world"),
    "characters": (lambda: os.path.exists(paths().characters_file), "You need to create characters first.", "/characters"),
}


def requires(*steps):
    """Redirect to an earlier step of the workflow if its file does not exist yet."""

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            for step in steps:
                exists, message, target = _REQUIREMENTS[step]
                if not exists():
                    flash(message, "warning")
                    return redirect(target)
            return view(*args, **kwargs)

        return wrapper

    return decorator
