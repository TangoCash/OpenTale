"""Pure text parsers for model output. No file or Flask access, so they are easy to test."""

import re
from typing import Dict, List, Optional, Tuple

from config import chapter_words

# ----------------------------------------------------------------------
# Outline -> chapter list
# ----------------------------------------------------------------------


def _chapter_header_re() -> "re.Pattern":
    words = "|".join(re.escape(w) for w in chapter_words())
    # A chapter header on its own line, optionally as markdown heading/bold:
    #   Chapter 1: Title | **Kapitel 2 - Titel** | ## Chapitre 3. Titre
    return re.compile(
        rf"^[ \t]*(?:#+[ \t]*)?\**[ \t]*(?:{words})[ \t]+(\d+)[ \t]*\**[ \t]*[:.\-–—][ \t]*(.*)$",
        re.IGNORECASE | re.MULTILINE,
    )


def _placeholder_chapters(num_chapters: int) -> List[Dict]:
    return [
        {"chapter_number": i, "title": f"Chapter {i}", "prompt": f"Content for chapter {i}"}
        for i in range(1, num_chapters + 1)
    ]


def parse_outline_to_chapters(outline_content: str, num_chapters: int) -> Tuple[List[Dict], Optional[str]]:
    """Split an outline into chapters.

    Returns (chapters, warning). warning is None when the outline parsed as expected;
    otherwise it says what went wrong, e.g. no chapter headers were found and
    placeholder chapters were created instead.
    """
    text = (outline_content or "").replace("\r\n", "\n")
    text = re.sub(r"\n{2,}", "\n\n", text).strip()

    start = text.find("OUTLINE:")
    end = text.find("END OF OUTLINE")
    if start != -1 and end != -1 and end > start:
        text = text[start + len("OUTLINE:"):end].strip()

    header_re = _chapter_header_re()
    # Drop markdown headings that are not chapter headers (acts, epilogue, ...).
    text = "\n".join(
        line for line in text.split("\n")
        if not line.lstrip().startswith("#") or header_re.match(line)
    )

    matches = list(header_re.finditer(text))
    chapters = []
    seen = set()
    for i, match in enumerate(matches):
        number = int(match.group(1))
        if number in seen:
            continue
        seen.add(number)
        title = match.group(2).strip().strip("*").strip()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body_lines = [ln.strip() for ln in text[match.end():body_end].split("\n") if ln.strip()]
        description = re.sub(r"\*+$", "", "\n".join(body_lines)).strip()
        chapters.append({
            "chapter_number": number,
            "title": title or f"Chapter {number}",
            "prompt": description,
        })

    chapters.sort(key=lambda c: c["chapter_number"])

    if not chapters:
        return _placeholder_chapters(num_chapters), (
            f"No chapter headings (like 'Chapter 1: Title') were found in the outline, "
            f"so {num_chapters} empty placeholder chapters were created. "
            "Check the outline format and save it again."
        )
    if num_chapters and len(chapters) != int(num_chapters):
        return chapters, (
            f"Found {len(chapters)} chapters in the outline, but {num_chapters} were requested."
        )
    return chapters, None


# ----------------------------------------------------------------------
# Chapter text clean-up for export
# ----------------------------------------------------------------------


def clean_chapter_text(content: str) -> str:
    """Strip internal drafting markers (SCENE:, SCENE FINAL:, END OF CHAPTER,
    EDITED_SCENE:, etc.) from chapter text so only the prose remains.

    Handles markdown-wrapped markers (e.g. **SCENE:**), escaped underscores
    (EDITED\\_SCENE:), word-count tails (SCENE FINAL: 5078 words), and scene
    headings without destroying real prose.
    """
    content = content.replace("\r\n", "\n").replace("\r", "\n")

    out = []
    for raw in content.split("\n"):
        line = raw.strip()

        if not line:
            out.append("")
            continue

        core = line.strip(" *").replace("\\_", "_").strip()
        norm = re.sub(r"\s+", " ", core).strip()

        if re.fullmatch(
            r"(SCENE\s*FINAL?\s*:?|EDITED\s*_?\s*SCENE\s*:?|END\s+OF\s+CHAPTER\s*\d*)",
            norm, re.IGNORECASE,
        ):
            continue
        if re.fullmatch(r"SCENE\s*FINAL\s*:\s*END\s+OF\s+CHAPTER\s*\d*", norm, re.IGNORECASE):
            continue
        if re.fullmatch(r"SCENE\s*FINAL\s*:\s*\d+\s+WORDS?", norm, re.IGNORECASE):
            continue
        if re.fullmatch(r"SCENE\s*FINAL?\s*:\s*CHAPTER\s+\d+\s*[-–].*", norm, re.IGNORECASE):
            continue

        # "SCENE: <text>": strip the prefix; drop short title-like remainders.
        scene_match = re.fullmatch(r"SCENE\s*:\s*(.*)", norm, re.IGNORECASE)
        if scene_match:
            rest = scene_match.group(1).strip()
            if not rest:
                continue
            if len(rest.split()) <= 6 and not re.search(r"[.!?]$", rest):
                continue
            out.append(rest)
            continue

        line = re.sub(
            r"\s*SCENE\s*FINAL\s*:\s*(END\s+OF\s+CHAPTER\s*\d*|\d+\s+WORDS?)",
            "", line, flags=re.IGNORECASE,
        )
        prefix_match = re.match(r"^SCENE\s*:\s+(.+)$", line, re.IGNORECASE)
        if prefix_match:
            line = prefix_match.group(1)

        if line.strip():
            out.append(line.strip())

    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text).strip("\n")
    return text.strip()


# ----------------------------------------------------------------------
# Continuity fix report
# ----------------------------------------------------------------------

_FIX_HEADER_LINE_RE = re.compile(
    r"^[ \t]*[*#]*[ \t]*-{0,3}[ \t]*\**FIX\s*#?\s*\d+", re.IGNORECASE | re.MULTILINE
)
_FIX_HEADER_ANYWHERE_RE = re.compile(r"---?\s*FIX\s*#?\d+", re.IGNORECASE)
_END_OF_FIX_RE = re.compile(r"---?\s*FIX|FIXING\s+COMPLETE|UNABLE\s+TO\s+FIX", re.IGNORECASE)


def parse_fix_report(fix_report: str) -> Tuple[List[Dict], List[str]]:
    """Parse "--- FIX #n ---" blocks into [{"chapter", "old", "new"}] plus error messages.

    Returns ([], [message]) when the report has no FIX blocks at all.
    """
    report = fix_report or ""
    # Prefer headers at the start of a line ("--- FIX #1 ---", "**FIX #2**"); fall back to
    # "--- FIX #n" anywhere. Text before the first header (an intro) is ignored.
    starts = [m.start() for m in _FIX_HEADER_LINE_RE.finditer(report)]
    if not starts:
        starts = [m.start() for m in _FIX_HEADER_ANYWHERE_RE.finditer(report)]
    if not starts:
        return [], [
            "No FIX blocks found in the report. The AI may not have produced properly formatted output."
        ]
    blocks = [report[a:b] for a, b in zip(starts, starts[1:] + [len(report)])]

    fixes, errors = [], []
    for i, block in enumerate(blocks, 1):
        lines = block.strip().split("\n")
        chapter_num = old_start = new_start = None

        for j, line in enumerate(lines):
            stripped = line.strip().strip("*").strip()
            if chapter_num is None:
                m = re.search(r"Chapter\s*:?\s*(\d+)", stripped, re.IGNORECASE)
                if m:
                    chapter_num = int(m.group(1))
            if re.match(r"Old\s+Text\s*:?", stripped, re.IGNORECASE):
                old_start = j + 1
            if re.match(r"Corrected\s+Text\s*:?", stripped, re.IGNORECASE):
                new_start = j + 1

        if chapter_num is None:
            errors.append(f"Fix #{i}: Could not determine chapter from block: {block[:100]}...")
            continue
        if old_start is None:
            errors.append(f"Fix #{i}: Could not find Old Text marker")
            continue
        if new_start is None or new_start <= old_start:
            errors.append(f"Fix #{i}: Could not find Corrected Text marker after Old Text")
            continue

        old_text = "\n".join(lines[old_start:new_start - 1]).strip()
        new_lines = []
        for line in lines[new_start:]:
            # "Corrected Text: UNABLE TO FIX: reason" is content, not the end of the block
            is_first = not any(l.strip() for l in new_lines)
            if _END_OF_FIX_RE.match(line) and not (is_first and line.strip().upper().startswith("UNABLE")):
                break
            new_lines.append(line)
        new_text = "\n".join(new_lines).strip()

        if not old_text:
            errors.append(f"Fix #{i}: Old Text is empty")
            continue
        if not new_text:
            errors.append(f"Fix #{i}: Corrected Text is empty")
            continue
        fixes.append({"chapter": chapter_num, "old": old_text, "new": new_text})

    return fixes, errors


# Characters the model often swaps when quoting: curly vs straight quotes, dashes, ellipsis.
_CHAR_FOLD = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "«": '"', "»": '"',
    "‹": "'", "›": "'",
    "–": "-", "—": "-", "‒": "-", "−": "-", " ": " ",
}
_FUZZY_THRESHOLD = 0.88


def _normalise_with_map(text: str):
    """Fold quotes/dashes, drop markdown emphasis (* and _), expand the ellipsis char and
    collapse whitespace. Returns (normalised, index_map) where index_map[i] is the position
    in `text` of normalised character i."""
    out, index_map = [], []
    prev_space = True
    for i, ch in enumerate(text):
        if ch in "*_":
            continue
        if ch == "…":
            for dot in "...":
                out.append(dot)
                index_map.append(i)
            prev_space = False
            continue
        ch = _CHAR_FOLD.get(ch, ch)
        if ch.isspace():
            if prev_space:
                continue
            ch = " "
            prev_space = True
        else:
            prev_space = False
        out.append(ch)
        index_map.append(i)
    while out and out[-1] == " ":
        out.pop()
        index_map.pop()
    return "".join(out), index_map


def _span_from_map(index_map, start: int, length: int) -> Tuple[int, int]:
    return index_map[start], index_map[start + length - 1] + 1


def _sentence_spans(text: str) -> List[Tuple[int, int]]:
    """Rough sentence boundaries (end punctuation or line breaks) as (start, end) spans."""
    spans, start = [], 0
    for m in re.finditer(r"[.!?…]+[\"'”’)\]]*\s+|\n+", text):
        end = m.end()
        if text[start:end].strip():
            spans.append((start, end))
        start = end
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def locate_passage(content: str, passage: str) -> Optional[Tuple[int, int, str]]:
    """Find `passage` in `content`. Returns (start, end, method) or None.

    method is "exact", "normalised" (quotes/dashes/whitespace/markdown differ) or
    "fuzzy" (a run of whole sentences that is at least 88% similar, and the only
    such run, so a wrong place is never picked when two passages look alike).
    """
    passage = (passage or "").strip()
    if not passage or not content:
        return None

    idx = content.find(passage)
    if idx != -1:
        return idx, idx + len(passage), "exact"

    norm_content, cmap = _normalise_with_map(content)
    norm_passage, _ = _normalise_with_map(passage)
    if not norm_passage:
        return None
    for haystack, needle in ((norm_content, norm_passage), (norm_content.casefold(), norm_passage.casefold())):
        idx = haystack.find(needle)
        if idx != -1:
            start, end = _span_from_map(cmap, idx, len(needle))
            return start, end, "normalised"

    # Fuzzy: compare against runs of whole sentences of similar length.
    from difflib import SequenceMatcher

    needle = norm_passage.casefold()
    sentences = _sentence_spans(content)
    n_needle = max(1, len(_sentence_spans(passage)))
    scored = []
    for size in {max(1, n_needle - 1), n_needle, n_needle + 1}:
        for i in range(0, len(sentences) - size + 1):
            start, end = sentences[i][0], sentences[i + size - 1][1]
            candidate = _normalise_with_map(content[start:end])[0].casefold()
            if abs(len(candidate) - len(needle)) > 0.4 * len(needle):
                continue
            matcher = SequenceMatcher(None, needle, candidate, autojunk=False)
            if matcher.real_quick_ratio() < _FUZZY_THRESHOLD or matcher.quick_ratio() < _FUZZY_THRESHOLD:
                continue
            ratio = matcher.ratio()
            if ratio >= _FUZZY_THRESHOLD:
                scored.append((ratio, start, end))
    if not scored:
        return None
    scored.sort(reverse=True)
    best = scored[0]
    # Ambiguous: another, non-overlapping run is almost as similar -> refuse to guess.
    for ratio, start, end in scored[1:]:
        overlaps = start < best[2] and best[1] < end
        if not overlaps and best[0] - ratio < 0.02:
            return None
    start, end = best[1], best[2]
    while end > start and content[end - 1].isspace():
        end -= 1
    return start, end, "fuzzy"


def apply_fix(content: str, old_text: str, new_text: str) -> Tuple[str, bool]:
    """Replace the passage old_text (found by locate_passage) with new_text.
    Returns (content, applied)."""
    found = locate_passage(content, old_text)
    if not found:
        return content, False
    start, end, _ = found
    return content[:start] + new_text.strip() + content[end:], True


# ----------------------------------------------------------------------
# Continuity report -> list of issues
# ----------------------------------------------------------------------

_ISSUE_HEADER_RE = re.compile(
    r"^[ \t]*[#*]*[ \t]*\[?(?P<category>[^\[\]\n:]{3,80}?)\]?[ \t]*\**[ \t]*:[ \t]*\**[ \t]*\[?[ \t]*"
    r"Severity[ \t]*:?[ \t]*(?P<severity>HIGH|MEDIUM|LOW)\]?",
    re.IGNORECASE | re.MULTILINE,
)
_FIELD_RE = re.compile(
    r"^[ \t]*[-*•]?[ \t]*\**(?P<key>Chapters?|Location|Issue|Evidence|Recommendation)\**[ \t]*:\**[ \t]*(?P<value>.*)$",
    re.IGNORECASE,
)


def _chapter_numbers(text: str) -> List[int]:
    words = "|".join(re.escape(w) for w in chapter_words()) + r"|Ch\.?"
    numbers = []
    for m in re.finditer(rf"(?:{words})\s*(\d+(?:\s*(?:,|and|und|et|y|e|&|-|–|to|bis)\s*\d+)*)", text, re.IGNORECASE):
        group = m.group(1)
        rng = re.fullmatch(r"(\d+)\s*(?:-|–|to|bis)\s*(\d+)", group.strip())
        if rng and int(rng.group(2)) - int(rng.group(1)) <= 50:
            numbers.extend(range(int(rng.group(1)), int(rng.group(2)) + 1))
        else:
            numbers.extend(int(n) for n in re.findall(r"\d+", group))
    return list(dict.fromkeys(numbers))


def parse_continuity_report(report: str) -> List[Dict]:
    """Split a continuity report into issues.

    Each issue: {"id", "category", "severity", "chapters", "location", "issue",
    "evidence", "recommendation", "text"} where "text" is the raw block (sent to the
    fixer) and "chapters" are the chapter numbers it mentions (may be empty).
    """
    report = (report or "").replace("\r\n", "\n")
    headers = list(_ISSUE_HEADER_RE.finditer(report))
    issues = []
    for i, m in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(report)
        block = report[m.start():end]
        block = re.split(r"\n\s*(?:SUMMARY\s*:|\[[^\]\n]+\]\s*:\s*No issues found)", block, flags=re.IGNORECASE)[0].strip()
        fields, current = {}, None
        for line in block.split("\n")[1:]:
            fm = _FIELD_RE.match(line)
            if fm:
                current = fm.group("key").lower().rstrip("s") if fm.group("key").lower().startswith("chapter") else fm.group("key").lower()
                fields[current] = fm.group("value").strip()
            elif current and line.strip():
                fields[current] = (fields[current] + "\n" + line.strip()).strip()
        chapters = _chapter_numbers("Chapter " + fields["chapter"]) if fields.get("chapter") else []
        if not chapters:
            chapters = _chapter_numbers(fields.get("location", ""))
        if not chapters:
            chapters = _chapter_numbers(fields.get("evidence", "") + "\n" + fields.get("issue", ""))
        issues.append({
            "id": len(issues) + 1,
            "category": m.group("category").strip(" *#[]"),
            "severity": m.group("severity").upper(),
            "chapters": chapters,
            "location": fields.get("location", ""),
            "issue": fields.get("issue", ""),
            "evidence": fields.get("evidence", ""),
            "recommendation": fields.get("recommendation", ""),
            "text": block,
        })
    return issues


_VERSION_HEADER_RE = re.compile(r"(?im)^[ \t>*#]*={2,}\s*(?:VERSION|VARIANT|VERSIONE?|VARIANTE)\s*\d+\s*={2,}[ \t*]*$")


def parse_variants(answer: str, limit: int = 5) -> List[str]:
    """Split a "=== VERSION n ===" answer into its versions. Without headers the whole
    answer is one version. Wrapping quotes and [passage] tags are removed."""
    answer = (answer or "").replace("\r\n", "\n").strip()
    parts = _VERSION_HEADER_RE.split(answer)
    if len(parts) > 1:
        parts = parts[1:]  # text before the first header is a preamble
    variants = []
    for part in parts:
        text = re.sub(r"\[/?passage\]", "", part, flags=re.I).strip()
        if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'“”":
            text = text[1:-1].strip()
        if text and text not in variants:
            variants.append(text)
    return variants[:limit]
