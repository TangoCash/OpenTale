from parsers import apply_fix, clean_chapter_text, parse_fix_report, parse_outline_to_chapters

ENGLISH_OUTLINE = """Here is your outline.

OUTLINE:
### Act 1: The Beginning

Chapter 1: The Storm
- Key Events:
    * A storm hits the village
    * Mara finds the map
- Setting: Coastal village

Chapter 2: **The Journey**
- Key Events:
    * They leave at dawn
    * As foreshadowed in Chapter 1: the map glows
- Setting: Forest road

### Epilogue
Chapter 3: Home
- Key Events:
    * Return
END OF OUTLINE
Hope this helps!"""


def test_english_outline():
    chapters, warning = parse_outline_to_chapters(ENGLISH_OUTLINE, 3)
    assert warning is None
    assert [c["chapter_number"] for c in chapters] == [1, 2, 3]
    assert [c["title"] for c in chapters] == ["The Storm", "The Journey", "Home"]
    assert "Mara finds the map" in chapters[0]["prompt"]
    # A "Chapter 1:" mention inside an event line is not a new chapter header
    assert "As foreshadowed in Chapter 1: the map glows" in chapters[1]["prompt"]
    assert "Act 1" not in chapters[0]["prompt"]
    assert "Epilogue" not in chapters[1]["prompt"]


def test_german_outline_with_translated_labels():
    outline = """OUTLINE:
Kapitel 1: Der Sturm
- Schlüsselereignisse:
    * Ein Sturm trifft das Dorf
Kapitel 2: Die Reise
- Schlüsselereignisse:
    * Aufbruch im Morgengrauen
END OF OUTLINE"""
    chapters, warning = parse_outline_to_chapters(outline, 2)
    assert warning is None
    assert [c["title"] for c in chapters] == ["Der Sturm", "Die Reise"]
    assert "Ein Sturm trifft das Dorf" in chapters[0]["prompt"]


def test_markdown_headings_and_other_separators():
    outline = """## **Chapter 1: Opening**
Something happens.
**Chapter 2 - Middle**
More happens.
Chapitre 3. Fin
The end."""
    chapters, warning = parse_outline_to_chapters(outline, 3)
    assert warning is None
    assert [c["title"] for c in chapters] == ["Opening", "Middle", "Fin"]
    assert chapters[1]["prompt"] == "More happens."


def test_duplicate_chapter_numbers_keep_first():
    outline = "Chapter 1: A\nfirst\nChapter 1: A again\nsecond\nChapter 2: B\nthird"
    chapters, _ = parse_outline_to_chapters(outline, 2)
    assert [c["title"] for c in chapters] == ["A", "B"]


def test_no_headers_gives_placeholders_and_warning():
    chapters, warning = parse_outline_to_chapters("Just some prose without any headings.", 4)
    assert len(chapters) == 4
    assert chapters[0]["title"] == "Chapter 1"
    assert warning and "No chapter headings" in warning


def test_count_mismatch_warns_but_keeps_chapters():
    chapters, warning = parse_outline_to_chapters("Chapter 1: Only one\nstuff", 5)
    assert len(chapters) == 1
    assert warning and "Found 1 chapters" in warning


def test_clean_chapter_text_removes_markers():
    raw = (
        "**SCENE:**\n"
        "SCENE: The Glow of Discovery\n"
        "SCENE: She walked into the room and looked around slowly, unsure.\n"
        "\n\n\n"
        "Real prose here. SCENE FINAL: 5078 words\n"
        "EDITED\\_SCENE:\n"
        "END OF CHAPTER 3\n"
    )
    assert clean_chapter_text(raw) == (
        "She walked into the room and looked around slowly, unsure.\n\nReal prose here."
    )


FIX_REPORT = """Some intro.
--- FIX #1 ---
Chapter: 2
Old Text:
The sky was green.
Corrected Text:
The sky was grey.
--- FIX #2 ---
Chapter: 2
Old Text:
Tom was ten.
Corrected Text:
Tom was twelve.
--- FIX #3 ---
Chapter: 3
Corrected Text:
missing old text
FIXING COMPLETE"""


def test_parse_fix_report():
    fixes, errors = parse_fix_report(FIX_REPORT)
    assert fixes == [
        {"chapter": 2, "old": "The sky was green.", "new": "The sky was grey."},
        {"chapter": 2, "old": "Tom was ten.", "new": "Tom was twelve."},
    ]
    assert errors == ["Fix #3: Could not find Old Text marker"]


def test_fix_report_starting_with_first_block_and_chapter_in_header():
    report = (
        "--- FIX #1 (Chapter 4) ---\nOld Text:\nA\nCorrected Text:\nB\n"
        "**FIX #2**\nChapter: 5\nOld Text:\nC\nCorrected Text:\nD"
    )
    fixes, errors = parse_fix_report(report)
    assert errors == []
    assert fixes == [
        {"chapter": 4, "old": "A", "new": "B"},
        {"chapter": 5, "old": "C", "new": "D"},
    ]


def test_parse_fix_report_without_blocks():
    fixes, errors = parse_fix_report("No issues found.")
    assert fixes == [] and "No FIX blocks" in errors[0]


def test_apply_fix_variants():
    content = "Line one.\nThe  sky   was green.\n"
    assert apply_fix(content, "Line one.", "Line 1.") == ("Line 1.\nThe  sky   was green.\n", True)
    new, applied = apply_fix("The sky was green.", "The  sky\nwas green.", "The sky was grey.")
    assert applied and new == "The sky was grey."
    assert apply_fix("abc", "xyz", "q") == ("abc", False)


# ---------------------------------------------------------------- passage matching

from parsers import locate_passage, parse_continuity_report

CHAPTER = (
    "He said, “It’s late — go.”\nShe left.\n\n"
    "The *red* door slammed. Tom was ten years old. Nothing else happened."
)


def test_locate_exact_and_normalised():
    assert locate_passage(CHAPTER, "She left.")[2] == "exact"
    start, end, method = locate_passage(CHAPTER, 'He said, "It\'s late - go."')
    assert method == "normalised" and CHAPTER[start:end] == "He said, “It’s late — go.”"
    start, end, method = locate_passage(CHAPTER, "The red door\n  slammed.")
    assert method == "normalised" and CHAPTER[start:end] == "The *red* door slammed."


def test_locate_fuzzy_and_rejects_unrelated():
    start, end, method = locate_passage(CHAPTER, "Tom was 10 years old.")
    assert method == "fuzzy" and CHAPTER[start:end] == "Tom was ten years old."
    assert locate_passage(CHAPTER, "A zebra crossed the road at dawn.") is None


def test_locate_refuses_ambiguous_fuzzy_match():
    text = "Anna opened the old door. Then she waited. Anna opened the cold door."
    assert locate_passage(text, "Anna opened the bold door.") is None


def test_apply_fix_keeps_surrounding_text():
    new, ok = apply_fix(CHAPTER, 'He said, "It\'s late - go."', "He said, “It’s early.”")
    assert ok and new.startswith("He said, “It’s early.”\nShe left.")


REPORT = """CONTINUITY REPORT:

[Character Name Consistency]: [Severity: HIGH]
- Chapters: 2, 5
- Location: Chapter 2 and Chapter 5
- Issue: Mara is called Mira.
- Evidence: Chapter 5: "Mira smiled."
- Recommendation: Use Mara.

**Timeline Inconsistencies**: Severity: MEDIUM
- Location: Kapitel 3-4
- Issue: Days don't add up.
- Evidence: "three days later"
- Recommendation: Change to two days.

[Setting Inconsistencies]: No issues found.

SUMMARY: 2 issues across 2 categories."""


def test_parse_continuity_report():
    issues = parse_continuity_report(REPORT)
    assert [(i["category"], i["severity"], i["chapters"]) for i in issues] == [
        ("Character Name Consistency", "HIGH", [2, 5]),
        ("Timeline Inconsistencies", "MEDIUM", [3, 4]),
    ]
    assert issues[0]["recommendation"] == "Use Mara."
    assert "No issues found" not in issues[1]["text"] and "SUMMARY" not in issues[1]["text"]
