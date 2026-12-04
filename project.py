"""Projects (books) and their file paths.

Each book lives in book_output/<project name>/. Paths are computed per request
(and cached on flask.g), so a long-running stream keeps writing to the book it
started in even if the active project is switched meanwhile.
"""

import os
import re
from dataclasses import dataclass

from flask import g, has_app_context

BASE_BOOK_DIR = "book_output"
TEXT_EXTENSION = ".txt"
ACTIVE_PROJECT_FILE = os.path.join(BASE_BOOK_DIR, ".active_project")
DEFAULT_PROJECT = "default"

# Letters (any script), digits, space, "-" and "_". No dots, slashes or drive letters.
_PROJECT_NAME_RE = re.compile(r"^[\w\- ]{1,64}$")


def validate_project_name(name) -> str:
    """Return the cleaned project name, or raise ValueError if it is not allowed."""
    name = (name or "").strip()
    if not _PROJECT_NAME_RE.fullmatch(name) or name == "__pycache__":
        raise ValueError(
            "Invalid project name. Use letters, digits, spaces, '-' or '_' (max 64 characters)."
        )
    base = os.path.abspath(BASE_BOOK_DIR)
    target = os.path.abspath(os.path.join(BASE_BOOK_DIR, name))
    if os.path.dirname(target) != base:
        raise ValueError("Invalid project name.")
    return name


def get_current_project_name() -> str:
    """The active project, as persisted in book_output/.active_project."""
    if os.path.exists(ACTIVE_PROJECT_FILE):
        with open(ACTIVE_PROJECT_FILE, "r", encoding="utf-8") as f:
            try:
                return validate_project_name(f.read())
            except ValueError:
                pass
    return DEFAULT_PROJECT


def set_current_project_name(name: str):
    """Persist the active project name (validated)."""
    name = validate_project_name(name)
    os.makedirs(BASE_BOOK_DIR, exist_ok=True)
    with open(ACTIVE_PROJECT_FILE, "w", encoding="utf-8") as f:
        f.write(name)
    if has_app_context():
        g.pop("project_paths", None)


def list_projects() -> list:
    """All projects (subdirectories of book_output/) with valid names."""
    projects = []
    if os.path.exists(BASE_BOOK_DIR):
        for entry in sorted(os.listdir(BASE_BOOK_DIR)):
            if not os.path.isdir(os.path.join(BASE_BOOK_DIR, entry)):
                continue
            try:
                projects.append(validate_project_name(entry))
            except ValueError:
                continue
    if DEFAULT_PROJECT not in projects:
        projects.insert(0, DEFAULT_PROJECT)
    return projects


@dataclass(frozen=True)
class ProjectPaths:
    """All file locations of one book."""

    name: str

    @property
    def book_dir(self) -> str:
        return os.path.join(BASE_BOOK_DIR, self.name)

    def _file(self, filename: str) -> str:
        return os.path.join(self.book_dir, filename)

    @property
    def world_file(self) -> str:
        return self._file(f"world{TEXT_EXTENSION}")

    @property
    def characters_file(self) -> str:
        return self._file(f"characters{TEXT_EXTENSION}")

    @property
    def synopsis_file(self) -> str:
        return self._file(f"synopsis{TEXT_EXTENSION}")

    @property
    def outline_file(self) -> str:
        return self._file(f"outline{TEXT_EXTENSION}")

    @property
    def chapters_json_file(self) -> str:
        return self._file("chapters.json")

    @property
    def outline_json_file(self) -> str:
        return self._file("outline.json")

    @property
    def master_prompt_file(self) -> str:
        return self._file(f"master_prompt{TEXT_EXTENSION}")

    @property
    def settings_file(self) -> str:
        return self._file("settings.json")

    @property
    def chapters_dir(self) -> str:
        return os.path.join(self.book_dir, "chapters")

    def chapter_file(self, chapter_number: int, kind: str = "") -> str:
        """Path of a per-chapter file. kind: "", "editor", "action_beats", "research_brief"."""
        suffix = f"_{kind}" if kind else ""
        return os.path.join(
            self.chapters_dir, f"chapter_{chapter_number}{suffix}{TEXT_EXTENSION}"
        )

    def scenes_dir(self, chapter_number: int) -> str:
        return os.path.join(self.chapters_dir, f"chapter_{chapter_number}_scenes")

    def ensure_dirs(self):
        os.makedirs(self.chapters_dir, exist_ok=True)


def paths() -> ProjectPaths:
    """Paths of the active project, fixed for the duration of the current request."""
    if has_app_context():
        cached = g.get("project_paths")
        if cached is None:
            cached = ProjectPaths(get_current_project_name())
            cached.ensure_dirs()
            g.project_paths = cached
        return cached
    p = ProjectPaths(get_current_project_name())
    p.ensure_dirs()
    return p
