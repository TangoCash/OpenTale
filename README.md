# OpenTale - AI Book Writer

A web-based application that guides you through the process of writing a book with AI assistance. The system uses AI models (OpenAI-compatible APIs) to help generate world settings, characters, outlines, and complete chapters.

## Features

- Web-based user interface with no authentication required
- Step-by-step guided book writing process
- Real-time AI generation of:
  - World settings and environments
  - Character profiles and development
  - Book outlines with chapter structure
  - Scene generation for individual chapters
  - Full chapter content
- Editable configuration via web UI
- Model selector — fetch available models directly from the API
- Connection tester — verify your API endpoint is reachable
- Progress tracking
- Ability to edit and save generated content
- All content stored in local files for easy access
- Multi-project support — work on multiple books simultaneously
- Story Bible — a summary and the established facts of every chapter, used as long-range memory
- Background jobs — generation keeps running (and saves) when you close or reload the tab
- Chapter history — every overwrite keeps a version you can restore
- Word count against each chapter's minimum; a chapter that comes out clearly too short is
  continued automatically (up to three times) until it nears the minimum
- Synopsis, world and characters build on each other: names and roles from the synopsis are kept
- Chat answers are shown as formatted Markdown
- Book progress in the header: planning steps, chapters written and words against the target;
  the home page shows which step is done and where to continue
- Write all chapters: one background job writes every chapter that has no text yet and saves
  each one as soon as it is finished (cancel keeps the finished chapters)
- Characters as cards: regenerate a single character (with an optional wish), delete it, or let
  the AI add a missing one; the full text stays editable
- Labels in the book language (e.g. "Rolle", "Wichtige Ereignisse" in a German book); only the
  markers the app parses stay in English
- Ctrl+S saves the page you are on; "Next" buttons wait until the step has content
- Right-click on selected text in an editor: shorter, longer, more detailed, more tension, as dialogue,
  your own instruction, … — the AI offers three versions and a click replaces the selection
  (Shift + right-click opens the browser's own menu, e.g. for spell-check)
- Continuity check with AI fix suggestions you can review side by side (word diff) and apply
- Export as Word (`.docx`), EPUB or Markdown
- English or German interface

## Architecture

The application consists of:

- **Flask Web Server**: Provides the user interface and manages the book generation process
- **AI Agents**: Specialized agents for different aspects of book creation:
  - Story planning
  - World building
  - Character development
  - Scene creation
  - Writing and editing
- **Prompt Management**: Centralized prompt templates in `prompts.py`
- **File Storage**: Local storage of all generated content in the `book_output` directory

## Quick Start

### Windows

Double-click `start.bat` — it will:
1. Check for Python 3.10+ and create a virtual environment (`.venv`) if it doesn't exist
2. Install the dependencies (only when `requirements.txt` changed since the last start)
3. Launch the web application and open it in your default browser

Or run from the command line (extra arguments are passed on, e.g. a different port):
```cmd
start.bat
start.bat --port 8080
```

### Linux / macOS

```bash
./start.sh
./start.sh --port 8080
```

The `start.sh` script does the same as `start.bat`.

Running `python web_app.py` directly starts the app without opening a browser; add `--open` to open it,
or `--port N` (or the `OPENTALE_PORT` environment variable) to use another port.

### Manual Setup

If you prefer to do things manually:

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run the app (and open it in the browser)
python web_app.py --open
```

## Usage

1. Start the web application (see **Quick Start** above).
2. Open your browser and navigate to:
   ```
   http://localhost:5000
   ```
3. Go to the **Configuration** page (`/config`) to set up your AI provider:
   - Enter the **Base URL** (e.g. `https://openrouter.ai/api/v1` or `http://localhost:11434/v1` for Ollama)
   - Enter your **API Key** (if required)
   - Click **Test** to verify the connection — the model list will auto-populate on success
   - Select your preferred **Model**
   - Adjust temperature, max tokens, etc.
   - Click **Save Configuration**

4. Follow the step-by-step writing workflow:
   - Create a synopsis
   - Build a world setting
   - Generate characters
   - Create a book outline
   - Work chapter by chapter to generate your book

## Book Writing Workflow

The application guides you through a logical book creation process:

1. **Synopsis**: Define the core idea and story direction
2. **World Building**: Define the setting, time period, and environment for your story
3. **Character Creation**: Generate the main characters for your book
4. **Outline Generation**: Create a chapter-by-chapter outline of your story
5. **Language & Narration**: Choose the book's language, point of view and tense (they apply to every
   chapter; the minimum number of words is set per chapter)
6. **Chapter Writing**:
   - Generate action beats for a chapter
   - Generate a complete chapter
   - Edit and refine using the editor agent
   - Proceed to the next chapter

## Output Structure

All generated content is saved in the `book_output` directory:
```
book_output/
├── .active_project           # Currently active project name
├── (project_name)/
│   ├── world.txt             # World setting
│   ├── characters.txt        # Character profiles
│   ├── synopsis.txt          # Story synopsis
│   ├── outline.txt           # Full book outline
│   ├── outline.json          # Structured outline data
│   ├── chapters.json         # Chapter metadata
│   ├── master_prompt.txt     # Master writing prompt
│   ├── settings.json         # Project-specific settings (incl. book language)
│   └── chapters/
│       ├── chapter_1.txt
│       ├── chapter_1_editor.txt       # Editor-reviewed version
│       ├── chapter_1_action_beats.txt # Action beats for the chapter
│       ├── chapter_1_notes.json       # Story Bible: summary and facts of the chapter
│       ├── history/                   # Earlier versions (20 per chapter file)
│       ├── chapter_2.txt
│       └── ...
```

## Configuration

All AI provider settings are stored in `config.json` in the project root. This file is auto-created with defaults on first run and can be edited at any time via the web UI (`/config` page).

### Configurable Parameters

| Parameter     | Description                                        | Default                          |
|---------------|----------------------------------------------------|----------------------------------|
| `base_url`    | API endpoint URL                                   | `https://openrouter.ai/api/v1`   |
| `api_key`     | API key (stored locally in config.json)            | (empty)                          |
| `model`       | Model identifier                                   | `google/gemini-2.5-flash`        |
| `temperature` | Controls randomness (0.0 - 2.0)                    | `0.7`                            |
| `top_p`       | Nucleus sampling threshold (0.0 - 1.0)             | `1.0`                            |
| `max_tokens`  | Maximum tokens per response                        | `10000`                          |
| `context_size`| Context window the model is loaded with (tokens); long inputs are split to fit. `0` = unknown | `32768` |
| `seed`        | Random seed for reproducible outputs               | `42`                             |
| `timeout`     | API request timeout in seconds                     | `1000`                           |
| `language`    | Default language the book is written in            | `English`                        |
| `story_notes_enabled` | Summarise chapters for the Story Bible and use it when writing | `true`        |
| `ui_language` | Interface language: `en` or `de`                   | `en`                             |
| `debug`       | Enable prompt debugging (saves prompts to `prompt_debugging/`) | `false`              |

### Book Language

Pick a **default language** on the `/config` page, and optionally a **language for the current book**
in the step **Language & Narration** (`/style`, stored in that book's `settings.json`, so each book can
use a different one). That page can be opened at any time; steps before it use the default language. The list offers English,
German, French, Spanish, Italian, Portuguese and Dutch; choose "Other…" to type any language name.

Every AI step (synopsis, world, characters, outline, chapters, review, chats, continuity) is told to write
in that language, descriptive labels included. Markers the app parses, such as `OUTLINE:` or `FIX #1`, stay in English;
the outline parser also accepts translated chapter words (`Kapitel 1:`, `Chapitre 1:`, …) and warns when it
finds no chapters. The exported `.docx` uses the language for chapter headings and Word's spell-check.

### Context size

Set **Context size** to the context length your model is loaded with (LM Studio: *Context Length*).
With LM Studio, **Detect** next to the field reads it from the server (the loaded length, or the
model's maximum when it is not loaded yet); save the configuration to keep it.
Prompts are checked against it before they are sent; a prompt that does not fit gives a clear message
instead of a failed request. The continuity check splits a long book into overlapping parts that fit.
Keep **Max Tokens** well below the context size: the answer has to fit into the same window.

### Story Bible

After a chapter is written or changed, the model writes a short summary and a list of established facts
for it (one extra request per changed chapter). The writer and the review get the summaries of all earlier
chapters ("story so far") and their facts, besides the end of the previous chapter; the continuity check
uses them when it checks the book in parts. View, correct or refresh them on the **Story Bible** page;
your corrections are kept when a chapter is summarised again. Switch it off with `story_notes_enabled`.

### Background jobs and history

Every AI generation runs on the server as a job: closing or reloading the tab does not stop it, and the
result is still saved. Other pages show running jobs with a Cancel button. Each time a chapter file is
overwritten, the old text is kept in `chapters/history/`; the **History** button next to the chapter
content lists the versions and restores one.

### Flask debugger

`app.run` no longer enables Flask's interactive debugger by default, because it can run code from the
browser. Set the environment variable `FLASK_DEBUG=1` to turn it on while developing.

### Changing Projects

You can create and switch between multiple book projects from the web interface using the project selector in the navigation bar.
Project names may contain letters, digits, spaces, `-` and `_` (up to 64 characters).

## Requirements

- Python 3.10+
- Dependencies listed in requirements.txt
- An OpenAI-compatible API endpoint (e.g. OpenRouter, Ollama, LM Studio, etc.)

## Code Layout

| File / folder     | Contents                                                        |
|-------------------|-----------------------------------------------------------------|
| `web_app.py`      | Entry point: creates the Flask app and registers the blueprints |
| `routes/`         | Routes: `main` (home, config, projects), `planning` (synopsis, world, characters, outline), `chapters` (writing, review, editor, scenes, action beats, research), `book` (export, continuity) |
| `agents.py`       | LangChain agents and their system prompts                       |
| `prompts.py`      | Prompt templates and the language directive                     |
| `parsers.py`      | Parsing of model output (outline, fix reports, chapter clean-up) |
| `storage.py`, `project.py` | Book files and per-request project paths               |
| `streaming.py`    | Background jobs and streamed responses; failures end with an `{"error": ...}` event and save nothing |
| `book_export.py`  | `.docx`, EPUB and Markdown export                               |
| `story.py`        | Story Bible: chapter summaries and facts                        |
| `budget.py`       | Token budgets: splitting chapters into batches that fit         |
| `i18n.py`, `locales/` | Interface translations (English text is the key)            |

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Tests run in a temporary folder and never call a model.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

This project is licensed under the MIT License - see the LICENSE file for details.