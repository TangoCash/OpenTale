"""Streamed model output, run as background jobs.

Every stream runs in its own server thread (a "job"). The browser receives the
job's events as server-sent events (SSE); if the browser disconnects (tab closed,
page reloaded), the job keeps running and still saves its result. A page can list
jobs (/jobs), re-attach to one (/jobs/<id>/stream) or cancel it.

Every stream ends with either {"content": "[DONE]"} or, if the model call fails,
{"error": "..."}. On failure or cancel the on_complete callback is not called, so a
partial result never overwrites a saved file.
"""

import json
import logging
import re
import threading
import time
import traceback
import uuid
from typing import Callable, Dict, Iterable, List, Optional

from flask import Response, current_app, g, has_request_context, request

from project import paths

log = logging.getLogger(__name__)

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
FINISHED_JOB_TTL = 30 * 60  # seconds a finished job stays listed

# Human-readable job names by endpoint ({n} = chapter number)
JOB_LABELS = {
    "chapters.chapter_stream": "Writing chapter {n}",
    "chapters.chapter_editor_stream": "Reviewing chapter {n}",
    "chapters.write_all_chapters_stream": "Writing all chapters",
    "chapters.finalize_action_beats_stream": "Action beats for chapter {n}",
    "chapters.action_beats_chat_stream": "Action beats chat (chapter {n})",
    "chapters.inline_llm_continue_stream": "Continuing text",
    "chapters.inline_llm_revise_stream": "Revising text",
    "planning.finalize_synopsis_stream": "Writing the synopsis",
    "planning.finalize_world_stream": "Writing the world setting",
    "planning.finalize_characters_stream": "Writing the characters",
    "planning.finalize_outline_stream": "Writing the outline",
    "planning.synopsis_chat_stream": "Synopsis chat",
    "planning.world_chat_stream": "World chat",
    "planning.characters_chat_stream": "Characters chat",
    "planning.outline_chat_stream": "Outline chat",
    "book.continuity_check_stream": "Continuity check",
    "book.continuity_fix_stream": "Continuity fixes",
    "book.story_bible_stream": "Updating the story bible",
}


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def error_message(exc: Exception) -> str:
    """A message for the user; context-window errors explain what to change."""
    from agents import ContextTooLongError

    if isinstance(exc, ContextTooLongError):
        return str(exc)
    text = str(exc)
    if re.search(r"exceed_context_size|context (length|size|window)|maximum context|too many tokens", text, re.I):
        n_ctx = re.search(r'"n_ctx"\s*:\s*(\d+)', text)
        n_prompt = re.search(r'"n_prompt_tokens"\s*:\s*(\d+)', text)
        detail = ""
        if n_ctx and n_prompt:
            detail = f" (request: {int(n_prompt.group(1)):,} tokens, model context: {int(n_ctx.group(1)):,})"
        if n_ctx:
            hint = f" Set Context size on the Configuration page to {int(n_ctx.group(1)):,}"
        else:
            hint = " Set Context size on the Configuration page to the model's context length"
        return (
            f"The request is too long for the model's context window{detail}.{hint} so long inputs "
            "are split, or load the model with a larger context length (LM Studio: Context Length)."
        )
    return f"The AI request failed: {type(exc).__name__}: {text}"


# ----------------------------------------------------------------------
# Jobs
# ----------------------------------------------------------------------


class Job:
    def __init__(self, label: str, project: str):
        self.id = uuid.uuid4().hex[:12]
        self.label = label
        self.project = project
        self.status = "running"  # running | done | error | cancelled
        self.error: Optional[str] = None
        self.started = time.time()
        self.finished: Optional[float] = None
        self.events: List[dict] = []
        self.cancel_requested = False
        self._cond = threading.Condition()

    def emit(self, payload: dict):
        with self._cond:
            self.events.append(payload)
            self._cond.notify_all()

    def finish(self, status: str, error: Optional[str] = None):
        with self._cond:
            self.status, self.error, self.finished = status, error, time.time()
            self._cond.notify_all()

    def tail(self, start: int = 0):
        """Yield events from `start` on, waiting for new ones until the job ends."""
        index = start
        while True:
            with self._cond:
                while index >= len(self.events) and self.status == "running":
                    self._cond.wait(timeout=15)
                    if index >= len(self.events) and self.status == "running":
                        break  # heartbeat below keeps the connection alive
                new = self.events[index:]
                running = self.status == "running"
            if not new and running:
                yield None
                continue
            for payload in new:
                yield payload
            index += len(new)
            if not running and index >= len(self.events):
                return

    def info(self) -> dict:
        return {
            "id": self.id, "label": self.label, "project": self.project, "status": self.status,
            "error": self.error, "started": self.started, "finished": self.finished,
        }


_jobs: Dict[str, Job] = {}
_jobs_lock = threading.Lock()


def _register(job: Job):
    now = time.time()
    with _jobs_lock:
        for jid in [j for j, job_ in _jobs.items() if job_.finished and now - job_.finished > FINISHED_JOB_TTL]:
            del _jobs[jid]
        _jobs[job.id] = job


def get_job(job_id: str) -> Optional[Job]:
    with _jobs_lock:
        return _jobs.get(job_id)


def list_jobs() -> List[dict]:
    with _jobs_lock:
        return [j.info() for j in sorted(_jobs.values(), key=lambda j: j.started)]


def _default_label() -> str:
    if not has_request_context():
        return "AI generation"
    from i18n import t

    template = t(JOB_LABELS.get(request.endpoint or "", "AI generation"))
    return template.format(n=(request.view_args or {}).get("chapter_number", ""))


def run_job(payloads: Iterable[dict], on_complete=None, label: Optional[str] = None,
            cancel_message: Optional[str] = None) -> Job:
    """Run `payloads` in a background thread. The thread has the app context and the
    project paths of the current request, so it keeps writing to the same book."""
    app = current_app._get_current_object()
    project_paths = paths()
    job = Job(label or _default_label(), project_paths.name)
    _register(job)

    def worker():
        with app.app_context():
            g.project_paths = project_paths
            collected = []
            try:
                for payload in payloads:
                    if job.cancel_requested:
                        close = getattr(payloads, "close", None)
                        if close:
                            close()
                        from i18n import t

                        job.emit({"error": cancel_message or t("Cancelled. Nothing was saved.")})
                        job.finish("cancelled", "Cancelled")
                        return
                    if payload.get("content"):
                        collected.append(payload["content"])
                    job.emit(payload)
                extra = on_complete("".join(collected)) if on_complete else None
                if extra:
                    job.emit(extra)
            except Exception as exc:  # report to the browser instead of a broken stream
                log.error("Job %s failed: %s\n%s", job.label, exc, traceback.format_exc())
                message = error_message(exc)
                job.emit({"error": message})
                job.finish("error", message)
                return
            job.emit({"content": "[DONE]"})
            job.finish("done")

    threading.Thread(target=worker, name=f"job-{job.id}", daemon=True).start()
    return job


def job_response(job: Job, start: int = 0) -> Response:
    """SSE response that follows a job. Disconnecting does not stop the job."""

    def generate():
        if start == 0:
            yield sse({"content": "", "job_id": job.id})
        for payload in job.tail(start):
            if payload is None:
                yield ": keep-alive\n\n"
            else:
                yield sse(payload)

    return Response(generate(), mimetype="text/event-stream", headers=SSE_HEADERS)


def stream_payloads(
    payloads: Iterable[dict],
    on_complete: Optional[Callable[[str], Optional[dict]]] = None,
    label: Optional[str] = None,
    cancel_message: Optional[str] = None,
) -> Response:
    """Run dict payloads as a background job and stream them; the "content" parts are
    collected and passed to on_complete. If on_complete returns a dict
    (e.g. {"warning": "..."}), it is sent before [DONE]."""
    return job_response(run_job(payloads, on_complete, label, cancel_message))


def stream_llm(
    stream: Iterable,
    on_complete: Optional[Callable[[str], Optional[dict]]] = None,
    label: Optional[str] = None,
) -> Response:
    """Stream LangChain message chunks (objects with .content) as a background job."""
    payloads = ({"content": chunk.content} for chunk in stream if chunk.content)
    return stream_payloads(payloads, on_complete, label)
