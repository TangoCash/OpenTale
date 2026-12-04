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
5. **Chapter Writing**:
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
| `seed`        | Random seed for reproducible outputs               | `42`                             |
| `timeout`     | API request timeout in seconds                     | `1000`                           |
| `language`    | Default language the book is written in            | `English`                        |
| `debug`       | Enable prompt debugging (saves prompts to `prompt_debugging/`) | `false`              |

### Book Language

Pick a **default language** on the `/config` page, and optionally a **language for the current book**
(stored in that book's `settings.json`, so each book can use a different one). The list offers English,
German, French, Spanish, Italian, Portuguese and Dutch; choose "Other…" to type any language name.

Every AI step (synopsis, world, characters, outline, chapters, review, chats, continuity) is told to write
in that language. Structural labels such as `Chapter 1:` or `FIX #1` stay in English so they can be parsed;
the outline parser also accepts translated chapter words (`Kapitel 1:`, `Chapitre 1:`, …) and warns when it
finds no chapters. The exported `.docx` uses the language for chapter headings and Word's spell-check.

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
| `streaming.py`    | Streamed responses; failures end with an `{"error": ...}` event and save nothing |
| `book_export.py`  | `.docx` export                                                  |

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