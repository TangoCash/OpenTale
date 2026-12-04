"""
Flask web application for OpenTale — powered by LangChain.

Routes live in routes/ (one blueprint per area); file access in storage.py and
project.py; model-output parsing in parsers.py.
"""

import os
import sys

import openai
from flask import Flask, jsonify

from agents import PROMPT_DEBUGGING_DIR, ContextTooLongError, check_openai_connection
from config import debug_enabled, get_config
from i18n import UI_LANGUAGES, t, translations, ui_language
from project import get_current_project_name, list_projects, paths
from routes import book, chapters, main, planning
from storage import book_status
from streaming import error_message


def format_number(n) -> str:
    """1234567 -> "1,234,567", or "1.234.567" when the interface is German."""
    try:
        text = f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)
    return text.replace(",", ".") if ui_language() == "de" else text


def plain_text(text, limit: int = 0) -> str:
    """Markdown from the model as one readable line: no bullets, stars, headings or lone labels."""
    import re

    parts = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^(?:\s*(?:[>#*\-•]+|\d+[.)]\s))+\s*", "", line)
        line = line.replace("**", "").replace("__", "").replace("*", "").strip()
        if not line or (line.endswith(":") and len(line) < 40):
            continue
        parts.append(line)
    out = " ".join(parts)
    if limit and len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + " …"
    return out


def create_app() -> Flask:
    app = Flask(__name__)
    # Only used to sign flash messages. Set OPENTALE_SECRET_KEY to keep them across restarts.
    app.secret_key = os.environ.get("OPENTALE_SECRET_KEY") or os.urandom(24)

    for module in (main, planning, chapters, book):
        app.register_blueprint(module.bp)

    @app.errorhandler(ContextTooLongError)
    def context_too_long(exc):
        return jsonify({"success": False, "error": error_message(exc)}), 400

    @app.errorhandler(openai.APIError)
    def model_error(exc):
        return jsonify({"success": False, "error": error_message(exc)}), 502

    @app.context_processor
    def inject_project():
        lang = ui_language()
        try:
            status = book_status()
        except Exception:  # never let the status break a page (e.g. the error page)
            status = None
        return {
            "book_status": status,
            "current_project": get_current_project_name(),
            "projects": list_projects(),
            "ui_lang": lang,
            "ui_languages": UI_LANGUAGES,
            "ui_strings": translations(lang),
        }

    app.jinja_env.globals["t"] = t
    app.jinja_env.filters["num"] = format_number
    app.jinja_env.filters["plain"] = plain_text

    with app.app_context():
        paths().ensure_dirs()

    return app


app = create_app()


def _flask_debug_requested() -> bool:
    """Flask's interactive debugger runs code from the browser, so it is opt-in only."""
    return os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "t", "yes")


def _parse_args(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Run the OpenTale web app.")
    parser.add_argument("--open", action="store_true", help="open the app in the default browser once it is ready")
    parser.add_argument("--port", type=int, default=int(os.environ.get("OPENTALE_PORT", 5000)),
                        help="port to listen on (default 5000, or OPENTALE_PORT)")
    return parser.parse_args(argv)


def _open_browser_when_ready(url: str, host: str, port: int, timeout: float = 30.0):
    """Open url in the default browser as soon as the server accepts connections."""
    import socket
    import threading
    import time
    import webbrowser

    def wait_and_open():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((host, port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            print(f"Server did not start within {int(timeout)} s; open {url} yourself.")
            return
        try:
            webbrowser.open(url)
        except Exception as e:  # no browser available (e.g. a server without a desktop)
            print(f"Could not open a browser ({e}); open {url} yourself.")

    threading.Thread(target=wait_and_open, daemon=True).start()


if __name__ == "__main__":
    # The status messages contain emoji; don't crash on consoles/log files that can't show them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parse_args()
    host = "127.0.0.1"
    url = f"http://{host}:{args.port}/"

    check_openai_connection(get_config())
    if debug_enabled():
        print("=" * 50)
        print("🚀 CAUTION: DEBUG mode is enabled.")
        print(f"📝 Prompts, requests, and responses will be saved to the '{PROMPT_DEBUGGING_DIR}' directory.")
        print("=" * 50)

    print(f"OpenTale is running at {url}  (press Ctrl+C to stop)")
    # With FLASK_DEBUG the reloader re-runs this file in a child process
    # (WERKZEUG_RUN_MAIN=true); open the browser only once, from the first process.
    if args.open and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        _open_browser_when_ready(url, host, args.port)
    app.run(host=host, port=args.port, debug=_flask_debug_requested())
