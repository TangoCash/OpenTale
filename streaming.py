"""Server-sent event (SSE) responses for streamed model output.

Every stream ends with either {"content": "[DONE]"} or, if the model call fails,
{"error": "..."}. On failure the on_complete callback is not called, so a partial
result never overwrites a saved file.
"""

import json
import logging
import traceback
from typing import Callable, Iterable, Optional

from flask import Response, stream_with_context

log = logging.getLogger(__name__)

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _error_message(exc: Exception) -> str:
    return f"The AI request failed: {type(exc).__name__}: {exc}"


def stream_payloads(
    payloads: Iterable[dict],
    on_complete: Optional[Callable[[str], Optional[dict]]] = None,
) -> Response:
    """Stream dict payloads; the "content" parts are collected and passed to on_complete.

    If on_complete returns a dict (e.g. {"warning": "..."}), it is sent before [DONE].
    """

    def generate():
        yield sse({"content": ""})
        collected = []
        try:
            for payload in payloads:
                if payload.get("content"):
                    collected.append(payload["content"])
                yield sse(payload)
            extra = on_complete("".join(collected)) if on_complete else None
            if extra:
                yield sse(extra)
        except Exception as exc:  # report to the browser instead of a broken stream
            log.error("Stream failed: %s\n%s", exc, traceback.format_exc())
            yield sse({"error": _error_message(exc)})
            return
        yield sse({"content": "[DONE]"})

    return Response(stream_with_context(generate()), mimetype="text/event-stream", headers=SSE_HEADERS)


def stream_llm(
    stream: Iterable,
    on_complete: Optional[Callable[[str], Optional[dict]]] = None,
) -> Response:
    """Stream LangChain message chunks (objects with .content) to the browser."""
    payloads = ({"content": chunk.content} for chunk in stream if chunk.content)
    return stream_payloads(payloads, on_complete)
