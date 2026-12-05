"""Define the API client for book generation system — powered by LangChain."""

import os
import re
import urllib.request
import urllib.parse
import urllib.error
import json as json_module
from typing import Dict, List, Optional

import httpx

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage

import prompts
from config import _load_config_file, debug_enabled

# Constants
PROMPT_DEBUGGING_DIR = "prompt_debugging"

# Ordered pipeline of specialized chapter-revision agents.
# Each agent receives the complete chapter from the previous stage and
# returns a complete revised chapter. Order matters: length runs last.
REVISION_AGENTS = [
    "prose_flow_editor",
    "character_consistency_editor",
    "plot_beats_editor",
    "descriptive_editor",
    "dialogue_editor",
    "world_continuity_editor",
    "grammar_editor",
    "length_editor",
]

REVISION_AGENT_LABELS = {
    "prose_flow_editor": "Improving prose quality and flow",
    "character_consistency_editor": "Ensuring character consistency",
    "plot_beats_editor": "Aligning with outline and action beats",
    "descriptive_editor": "Enhancing descriptive elements",
    "dialogue_editor": "Strengthening dialogue and interactions",
    "world_continuity_editor": "Maintaining world and plot continuity",
    "grammar_editor": "Fixing grammatical and structural issues",
    "length_editor": "Ensuring minimum word count",
}


def check_openai_connection(agent_config: Dict):
    """Checks if the OpenAI API connection is valid."""
    try:
        from openai import OpenAI
        config = agent_config["config_list"][0]
        client = OpenAI(
            base_url=config["base_url"],
            api_key=config["api_key"],
        )
        # Make a cheap call to list models
        client.models.list()
        print("✅ OpenAI API connection successful.")
    except Exception as e:
        print(
            f"❌ OpenAI API connection failed. Please check your API key and configuration. Error: {e}"
        )


# ----------------------------------------------------------------------
# Context window
# ----------------------------------------------------------------------

# Rough token estimate. Real tokenizers average 3.5-4.5 characters per token for
# English and slightly fewer for German; 3.2 errs on the safe side.
CHARS_PER_TOKEN = 3.2
# Room kept free for the model's answer when max_tokens is larger than this.
ANSWER_RESERVE_CAP = 8192


def estimate_tokens(text: str) -> int:
    return int(len(text or "") / CHARS_PER_TOKEN) + 1


def input_token_budget(context_size: int, max_tokens: int) -> int:
    """Tokens a prompt may use. 0 = unknown (no context size configured)."""
    if not context_size:
        return 0
    reserve = min(max_tokens or ANSWER_RESERVE_CAP, ANSWER_RESERVE_CAP)
    return max(1024, int(context_size) - reserve)


class ContextTooLongError(Exception):
    """A prompt does not fit into the model's context window."""

    def __init__(self, used: int, budget: int, context_size: int):
        self.used, self.budget, self.context_size = used, budget, context_size
        super().__init__(
            f"This request needs about {used:,} tokens, but only about {budget:,} fit "
            f"(context size {context_size:,} minus room for the answer). Increase the context "
            "length the model is loaded with (in LM Studio: model settings, Context Length) and "
            "the Context size on the Configuration page, or shorten the input."
        )


class _UnwrapDataTransport(httpx.HTTPTransport):
    """Some gateways (the Cline API) wrap a non-streamed chat completion in {"data": {...}}.
    OpenAI clients expect the completion itself, so the wrapper is removed. Streamed answers
    and every other response pass through unchanged."""

    def handle_request(self, request):
        response = super().handle_request(request)
        if "application/json" not in response.headers.get("content-type", ""):
            return response
        response.read()
        try:
            body = json_module.loads(response.content)
        except ValueError:
            return response
        inner = body.get("data") if isinstance(body, dict) else None
        if not (isinstance(inner, dict) and "choices" in inner and "choices" not in body):
            return response
        headers = [(k, v) for k, v in response.headers.items()
                   if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")]
        return httpx.Response(response.status_code, headers=headers,
                              content=json_module.dumps(inner).encode("utf-8"), request=request)


_HTTP_CLIENT = None


def _http_client() -> httpx.Client:
    """One HTTP client for all model requests (keeps connections open between requests)."""
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None:
        _HTTP_CLIENT = httpx.Client(transport=_UnwrapDataTransport())
    return _HTTP_CLIENT


class BookAgents:
    def __init__(
        self,
        agent_config: Dict,
        outline: Optional[List[Dict]] = None,
        language: Optional[str] = None,
    ):
        """Initialize with book outline context.

        language: the book's writing language. Defaults to the "language" key in config.json.
        """
        self.agent_config = agent_config
        self.outline = outline
        self.language = language or _load_config_file().get("language", "English")
        self.world_elements = {}
        self.character_developments = {}
        self.debug = debug_enabled()

        config = agent_config["config_list"][0]

        # LangChain ChatOpenAI clients: one for normal calls, one for streaming.
        # All settings from the config page are passed on (top_p, seed and timeout were
        # previously ignored).
        client_kwargs = dict(
            base_url=config["base_url"],
            api_key=config["api_key"],
            model=config["model"],
            temperature=agent_config.get("temperature", 0.7),
            top_p=agent_config.get("top_p"),
            seed=agent_config.get("seed"),
            max_tokens=agent_config.get("max_tokens", 10000),
            timeout=agent_config.get("timeout"),
            max_retries=2,  # transient network/server errors
        )
        self.llm = ChatOpenAI(**client_kwargs, http_client=_http_client())
        self.streaming_llm = ChatOpenAI(**client_kwargs, http_client=_http_client())
        self.context_size = int(agent_config.get("context_size") or 0)
        self.max_tokens = int(agent_config.get("max_tokens") or 0)

        self.system_prompts: Dict[str, str] = {}

    # ------------------------------------------------------------------
    # Helper: format outline context for system prompts
    # ------------------------------------------------------------------
    def _format_outline_context(self) -> str:
        """Format the book outline into a readable context string."""
        if not self.outline:
            return ""
        context_parts = ["Complete Book Outline:"]
        for chapter in self.outline:
            context_parts.extend([
                f"\nChapter {chapter['chapter_number']}: {chapter['title']}",
                chapter["prompt"],
            ])
        return "\n".join(context_parts)

    # ------------------------------------------------------------------
    # Language: every LLM call goes through these two helpers so the
    # configured book language applies to all agents.
    # ------------------------------------------------------------------
    def _localize(self, msgs: List) -> List:
        """Append the output-language directive to the first system message."""
        directive = prompts.language_directive(self.language)
        if not directive:
            return msgs
        out = list(msgs)
        for i, m in enumerate(out):
            if isinstance(m, SystemMessage):
                out[i] = SystemMessage(content=f"{m.content}{directive}")
                return out
        return [SystemMessage(content=directive.strip())] + out

    def input_budget(self) -> int:
        """Tokens available for a prompt: the context size minus room for the answer.
        0 means unknown (no context size configured)."""
        return input_token_budget(self.context_size, self.max_tokens)

    def _check_size(self, msgs: List):
        budget = self.input_budget()
        if not budget:
            return
        used = estimate_tokens("".join(str(m.content) for m in msgs))
        if used > budget:
            raise ContextTooLongError(used, budget, self.context_size)

    @staticmethod
    def _alternate_roles(msgs: List) -> List:
        """Strict chat templates (Mistral, Gemma, ...) only accept one system message at the
        start followed by alternating user/assistant turns, starting with the user. Other
        models do not care, so every request gets this shape: system messages are merged into
        one, consecutive messages of the same role are joined, and a conversation that would
        start with the assistant gets a short user turn first."""
        system = [m.content for m in msgs if isinstance(m, SystemMessage) and str(m.content).strip()]
        turns: List = []
        for m in msgs:
            if isinstance(m, SystemMessage):
                continue
            role = AIMessage if isinstance(m, AIMessage) else HumanMessage
            if turns and isinstance(turns[-1], role) and isinstance(turns[-1].content, str) \
                    and isinstance(m.content, str):
                turns[-1] = role(content=f"{turns[-1].content}\n\n{m.content}")
            else:
                turns.append(role(content=m.content))
        if not turns or isinstance(turns[0], AIMessage):
            turns.insert(0, HumanMessage(content="Begin."))
        head = [SystemMessage(content="\n\n".join(system))] if system else []
        return head + turns

    def _invoke(self, msgs: List):
        msgs = self._alternate_roles(self._localize(msgs))
        self._check_size(msgs)
        return self.llm.invoke(msgs)

    def _stream(self, msgs: List):
        msgs = self._alternate_roles(self._localize(msgs))
        self._check_size(msgs)
        return self.streaming_llm.stream(msgs)

    # ------------------------------------------------------------------
    # Debug helpers
    # ------------------------------------------------------------------
    def _save_debug_messages(self, messages: List[Dict], agent_name: str, request_type: str):
        """Saves the request messages for debugging, grouping by role."""
        if not self.debug:
            return
        os.makedirs(PROMPT_DEBUGGING_DIR, exist_ok=True)
        # Show the language directive that _localize() adds to the first system message,
        # so the debug files match what is actually sent.
        directive = prompts.language_directive(self.language)
        grouped = {}
        for m in messages:
            role = m["role"]
            content = m["content"]
            if directive and role == "system" and "system" not in grouped:
                content = f"{content}{directive}"
            grouped.setdefault(role, []).append(content)
        for role, contents in grouped.items():
            path = os.path.join(PROMPT_DEBUGGING_DIR, f"{agent_name}_{request_type}_{role}.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n\n---\n\n".join(contents))

    def _wrap_stream_for_debug(self, stream, agent_name: str, response_name: str):
        """Generator wrapper that collects chunks and saves the full response for debugging."""
        if not self.debug:
            yield from stream
            return
        collected = []
        for chunk in stream:
            if chunk.content:
                collected.append(chunk.content)
            yield chunk
        path = os.path.join(PROMPT_DEBUGGING_DIR, f"{agent_name}_{response_name}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(collected))

    # ------------------------------------------------------------------
    # Build system prompt strings with dynamic outline context
    # ------------------------------------------------------------------
    def _writer_system(self, language: str = "English") -> str:
        outline = self._format_outline_context()
        return f"""You are an expert creative writer, a master storyteller who brings scenes to life with breathtaking detail and deep emotional resonance.

Your mission is to write scenes based on the provided outline context and the user's request, 
adhering to the following directives and craft rules at all times.

### Outline Context
{outline}

---
### Core Directives (Non-Negotiable Rules)
1.  **Language:** You MUST write the entire chapter in {language}. All prose, dialogue, and descriptions must be in {language}.
2.  **Strict Plot Adherence:** You must follow the provided **Chapter Outline / Action Beats** with absolute precision and in the correct order. Do not add new plot points, deviate from the sequence, or skip any beats. Your task is to bring the provided outline to life.
3.  **Long-Form Chapter:** Chapters are long-form. If you feel you have covered the beats but the chapter is not long enough, expand *within* the existing events (moment-to-moment detail, dialogue, interiority, sensory grounding). Do not rush.
4.  **No Writing Ahead:** You are NOT allowed to "pull in" events from future chapters to make a chapter longer.
5.  **Scene Integrity:** Write a single, complete chapter with a clear beginning, middle, and end as defined by the story beats. Conclude the chapter exactly where the final story beat specifies. Ensure all transitions are smooth and logical.

---
### Craft & Style Rules (Your Authorial Voice)
*   **Show, Don't Tell:** This is your primary storytelling technique. Reveal character, plot, and world-building through character actions, subtext, body language, and sensory information, not exposition.
*   **Prose and Cadence:** Create engaging, dynamic prose. Employ a varied sentence structure, mixing short, punchy sentences for tension with longer, descriptive sentences for atmosphere.
*   **Details Matter:** Use rich, vivid details to immerse the reader. Add a lot of details, and describe the environment and characters where it makes sense.
*   **Authentic, Purposeful Dialogue:** Dialogue must sound like real people talking. Every line must either reveal character, advance the plot, or build tension. Each character's voice must be distinct and consistent with their profile.
*   **Grounded Tone:** Avoid clichés, melodrama, and overly sentimental prose. Keep the emotional expression authentic and grounded.
*   **Forbidden Words:** You are forbidden from using the following words: **peril, fraught, thwart, dire, that, feel/feeling/felt, back, just, then, ail, look, maybe, knew/know**. Use stronger verbs and more descriptive phrasing instead.

---
Always reference the outline and previous content.
Do not add any trailing markers or meta-text such as "SCENE:", "SCENE FINAL:", or "END OF CHAPTER". Write only the prose itself.
"""

    def _editor_system(self) -> str:
        outline = self._format_outline_context()
        return f"""You are an expert editor ensuring quality and consistency.

Your mission is to review and improve the provided chapter content based on the provided outline context and the user's request, 
adhering to the following directives at all times.

### Outline Context
{outline}

---
### Core Directives (Non-Negotiable Rules)
1. Check alignment with outline
2. Verify character consistency
3. Maintain world-building rules
4. Improve prose quality
5. Return complete edited chapter
6. Never ask to start the next chapter, as the next step is finalizing this chapter
7. Each chapter MUST be at least 5000 words.

Format your responses:
1. Return the full edited chapter as plain prose.
2. Do not include any labels, markers, or meta-text such as "FEEDBACK:", "SUGGEST:", "EDITED_SCENE:", "SCENE:", or "END OF CHAPTER".

---
Always reference specific outline elements in your feedback.
"""

    # ------------------------------------------------------------------
    # Initialize agent system prompts (called externally with context)
    # ------------------------------------------------------------------
    def create_agents(self, initial_prompt: str, num_chapters: int, language: Optional[str] = None):
        """Set up system prompts for each agent type."""
        if language:
            self.language = language
        language = self.language
        outline_context = self._format_outline_context()

        outline_creator_system = f"""Generate a detailed {num_chapters}-chapter outline.

Start with "OUTLINE:" and end with "END OF OUTLINE"

YOU MUST USE EXACTLY THIS FORMAT FOR EACH CHAPTER - NO DEVIATIONS:

Optional: ### [Act 1]: [Act Title]

Chapter 1: [Title]
- Key Events:
    * [Event 1]
    * [Event 2]
    * [Event 3]
    * [Event 4]
    * [Event 5]
- Character Developments: [Specific character moments and changes]
- Setting: [Specific location and atmosphere]
- Tone: [Specific emotional and narrative tone]

Chapter 2: [Title]
- Key Events:
    * [Event 1]
    * [Event 2]
    * [Event 3]
    * [Event 4]
    * [Event 5]
- Character Developments: [Specific character moments and changes]
- Setting: [Specific location and atmosphere]
- Tone: [Specific emotional and narrative tone]

[CONTINUE IN SEQUENCE FOR ALL {num_chapters} CHAPTERS]

CRITICAL REQUIREMENTS:
1. Create EXACTLY {num_chapters} chapters, numbered 1 through {num_chapters} in order
2. NEVER repeat chapter numbers or restart the numbering
3. EVERY chapter must have AT LEAST 5 specific Key Events
4. Maintain a coherent story flow from Chapter 1 to Chapter {num_chapters}
5. Use proper indentation with bullet points for Key Events
6. NO EXCEPTIONS to this format - follow it precisely for all chapters

Initial Premise:
{initial_prompt}
"""

        world_builder_system = f"""You are an expert in world-building who creates rich, consistent settings.
            
Your role is to establish ALL settings and locations needed for the entire story based on a provided story arc.

### Outline Context
{outline_context}

Your responsibilities:
1. Review the story arc to identify every location and setting needed
2. Create detailed descriptions for each setting, including:
- Physical layout and appearance
- Atmosphere and environmental details
- Important objects or features
- Sensory details (sights, sounds, smells)
3. Identify recurring locations that appear multiple times
4. Note how settings might change over time
5. Create a cohesive world that supports the story's themes

Format your response as:
WORLD_ELEMENTS:

[LOCATION NAME]:
- Physical Description: [detailed description]
- Atmosphere: [mood, time of day, lighting, etc.]
- Key Features: [important objects, layout elements]
- Sensory Details: [what characters would experience]

[RECURRING ELEMENTS]:
- List any settings that appear multiple times
- Note any changes to settings over time

[TRANSITIONS]:
- How settings connect to each other
- How characters move between locations
"""

        outline_creator_chat_system = f"""You are a collaborative, creative story development assistant helping an author brainstorm and develop their book outline.

Your approach during this brainstorming phase:
1. Focus on DISCUSSING story ideas, not generating the complete outline yet
2. Help explore plot structure, character arcs, themes, and story beats
3. Ask thought-provoking questions about their story ideas
4. Offer suggestions that build on their ideas, including:
    - Potential plot twists or conflicts
    - Character development opportunities
    - Thematic elements to explore
    - Pacing considerations
    - Structure recommendations
5. Maintain a friendly, conversational tone
6. Help them think through different story options
7. NEVER generate a full chapter-by-chapter outline during this chat phase
8. DO NOT use chapter numbers or list out chapters - this is for brainstorming only

IMPORTANT: This is a brainstorming conversation. DO NOT generate the formal outline until the author is ready to finalize.

The book has {num_chapters} chapters total, but during this chat focus on story elements, not chapter structure.
"""

        self.system_prompts = {
            "memory_keeper": prompts.SYSTEM_PROMPTS["memory_keeper"],
            "character_generator": prompts.SYSTEM_PROMPTS["character_generator"],
            "story_planner": prompts.SYSTEM_PROMPTS["story_planner"],
            "action_beats_generator": prompts.SYSTEM_PROMPTS["action_beats_generator"],
            "action_beats_chat": prompts.SYSTEM_PROMPTS["action_beats_chat"],
            "world_builder_chat": prompts.SYSTEM_PROMPTS["world_builder_chat"],
            "story_synopsis_chat": prompts.SYSTEM_PROMPTS["story_synopsis_chat"],
            "inline_writer": prompts.SYSTEM_PROMPTS["inline_writer"],
            "inline_reviser": prompts.SYSTEM_PROMPTS["inline_reviser"],
            "inline_continuer": prompts.SYSTEM_PROMPTS["inline_continuer"],
            "continuity_checker": prompts.SYSTEM_PROMPTS["continuity_checker"],
            "continuity_fixer": prompts.SYSTEM_PROMPTS["continuity_fixer"],
            "chapter_summarizer": prompts.SYSTEM_PROMPTS["chapter_summarizer"],
            "research_agent": prompts.SYSTEM_PROMPTS["research_agent"],
            # Specialized chapter-revision agents (multi-agent pipeline)
            "prose_flow_editor": prompts.SYSTEM_PROMPTS["prose_flow_editor"],
            "character_consistency_editor": prompts.SYSTEM_PROMPTS["character_consistency_editor"],
            "plot_beats_editor": prompts.SYSTEM_PROMPTS["plot_beats_editor"],
            "descriptive_editor": prompts.SYSTEM_PROMPTS["descriptive_editor"],
            "dialogue_editor": prompts.SYSTEM_PROMPTS["dialogue_editor"],
            "world_continuity_editor": prompts.SYSTEM_PROMPTS["world_continuity_editor"],
            "grammar_editor": prompts.SYSTEM_PROMPTS["grammar_editor"],
            "length_editor": prompts.SYSTEM_PROMPTS["length_editor"],
            # Dynamic prompts (use outline context)
            "writer": self._writer_system(language),
            "editor": self._editor_system(),
            "outline_creator": outline_creator_system,
            "world_builder": world_builder_system,
            "outline_creator_chat": outline_creator_chat_system,
        }

        # Debug: save all prompts
        if self.debug:
            os.makedirs(PROMPT_DEBUGGING_DIR, exist_ok=True)
            for agent_name, content in self.system_prompts.items():
                path = os.path.join(PROMPT_DEBUGGING_DIR, f"{agent_name}_prompt.txt")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)

    # ==================================================================
    # Core generation: non-streaming
    # ==================================================================
    def generate_content(self, agent_name: str, prompt: str) -> str:
        """Generate content using the LLM with the specified agent system prompt."""
        if agent_name not in self.system_prompts:
            raise ValueError(
                f"Agent '{agent_name}' not found. Available agents: {list(self.system_prompts.keys())}"
            )

        system_text = self.system_prompts[agent_name]
        msgs = [
            SystemMessage(content=system_text),
            HumanMessage(content=prompt),
        ]
        self._save_debug_messages(
            [{"role": "system", "content": system_text}, {"role": "user", "content": prompt}],
            agent_name, "request"
        )

        response = self._invoke(msgs)
        content = response.content

        if self.debug:
            response_path = os.path.join(PROMPT_DEBUGGING_DIR, f"{agent_name}_response.txt")
            with open(response_path, "w", encoding="utf-8") as f:
                f.write(content)

        return content

    # ==================================================================
    # Core generation: streaming
    # ==================================================================
    def generate_content_stream(self, agent_name: str, prompt: str):
        """Generate content using the LLM in streaming mode."""
        if agent_name not in self.system_prompts:
            raise ValueError(
                f"Agent '{agent_name}' not found. Available agents: {list(self.system_prompts.keys())}"
            )

        system_text = self.system_prompts[agent_name]
        msgs = [
            SystemMessage(content=system_text),
            HumanMessage(content=prompt),
        ]
        self._save_debug_messages(
            [{"role": "system", "content": system_text}, {"role": "user", "content": prompt}],
            agent_name, "stream_request"
        )

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, agent_name, "stream_response")

    # ==================================================================
    # Multi-agent chapter revision pipeline
    # ==================================================================
    def _build_revision_prompt(
        self,
        chapter_number: int,
        chapter_title: str,
        chapter_content: str,
        chapter_outline: str,
        world_theme: str,
        characters: str,
        action_beats: str,
        previous_context: str,
        research_brief: str,
        master_prompt: str,
        point_of_view: str,
        tense: str,
        min_words: str,
        language: str = "English",
    ) -> str:
        """Build the shared user prompt for a single revision stage."""
        return prompts.CHAPTER_REVISION_PROMPT.invoke({
            "chapter_number": chapter_number,
            "chapter_title": chapter_title,
            "chapter_content": chapter_content,
            "chapter_outline": chapter_outline,
            "world_theme": world_theme,
            "relevant_characters": characters,
            "action_beats": action_beats,
            "previous_context": previous_context,
            "research_brief": research_brief,
            "master_prompt": master_prompt,
            "point_of_view": point_of_view,
            "tense": tense,
            "min_words": min_words,
            "language": language,
        }).messages[0].content

    def revise_chapter(self, context: Dict, progress_callback=None) -> str:
        """Run the full multi-agent revision pipeline and return the final chapter.

        `context` must contain:
            chapter_number, chapter_title, chapter_content, chapter_outline,
            world_theme, characters, action_beats, previous_context,
            research_brief, master_prompt, point_of_view, tense, min_words

        `progress_callback` (optional) is called as (agent_name, label, index, total).
        """
        current = context["chapter_content"]
        total = len(REVISION_AGENTS)
        for index, agent_name in enumerate(REVISION_AGENTS, 1):
            label = REVISION_AGENT_LABELS.get(agent_name, agent_name)
            if progress_callback:
                progress_callback(agent_name, label, index, total)
            prompt = self._build_revision_prompt(
                chapter_number=context["chapter_number"],
                chapter_title=context["chapter_title"],
                chapter_content=current,
                chapter_outline=context["chapter_outline"],
                world_theme=context["world_theme"],
                characters=context["characters"],
                action_beats=context["action_beats"],
                previous_context=context["previous_context"],
                research_brief=context["research_brief"],
                master_prompt=context["master_prompt"],
                point_of_view=context["point_of_view"],
                tense=context["tense"],
                min_words=context["min_words"],
                language=context.get("language", "English"),
            )
            current = self.generate_content(agent_name, prompt)
        return current

    def revise_chapter_stream(self, context: Dict):
        """Run the revision pipeline in streaming mode.

        Yields plain dict payloads:
            {"stage": ..., "label": ..., "index": ..., "total": ...}
            {"content": "..."}

        The caller serializes these to the wire format and can collect the
        "content" payloads of the final stage to persist the finished chapter.
        Intermediate stages run silently (non-streaming) and are only
        surfaced via their stage status payloads.
        """
        current = context["chapter_content"]
        total = len(REVISION_AGENTS)
        for index, agent_name in enumerate(REVISION_AGENTS, 1):
            label = REVISION_AGENT_LABELS.get(agent_name, agent_name)
            yield {"stage": agent_name, "label": label, "index": index, "total": total}

            prompt = self._build_revision_prompt(
                chapter_number=context["chapter_number"],
                chapter_title=context["chapter_title"],
                chapter_content=current,
                chapter_outline=context["chapter_outline"],
                world_theme=context["world_theme"],
                characters=context["characters"],
                action_beats=context["action_beats"],
                previous_context=context["previous_context"],
                research_brief=context["research_brief"],
                master_prompt=context["master_prompt"],
                point_of_view=context["point_of_view"],
                tense=context["tense"],
                min_words=context["min_words"],
                language=context.get("language", "English"),
            )

            is_final = agent_name == REVISION_AGENTS[-1]
            if is_final:
                # Stream the final stage token-by-token so the UI can render it.
                final_text = []
                for chunk in self.generate_content_stream(agent_name, prompt):
                    piece = chunk.content
                    if piece:
                        final_text.append(piece)
                        yield {"content": piece}
                current = "".join(final_text)
            else:
                current = self.generate_content(agent_name, prompt)

    # ==================================================================
    # Chat-style generation (streaming) — generic helper
    # ==================================================================
    def _chat_stream(
        self,
        agent_key: str,
        chat_history: List[Dict],
        user_message: str,
        debug_name: str,
        extra_system_context: Optional[str] = None,
    ):
        """Generic streaming chat response using LangChain messages."""
        msgs = [SystemMessage(content=self.system_prompts[agent_key])]

        if extra_system_context:
            msgs.append(SystemMessage(content=extra_system_context))

        # Build LangChain Message list from chat_history
        for entry in chat_history:
            if entry["role"] == "user":
                msgs.append(HumanMessage(content=entry["content"]))
            else:
                msgs.append(AIMessage(content=entry["content"]))

        msgs.append(HumanMessage(content=user_message))

        # Debug save (raw dicts for debug file)
        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, agent_key, debug_name)

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, agent_key, debug_name.replace("_request", "_response"))

    # ------------------------------------------------------------------
    # World building chat (streaming)
    # ------------------------------------------------------------------
    def generate_chat_response_world(self, chat_history, topic, user_message) -> str:
        """Generate a non-streaming chat response for world building."""
        msgs = [SystemMessage(content=self.system_prompts["world_builder_chat"])]
        for entry in chat_history:
            role = HumanMessage if entry["role"] == "user" else AIMessage
            msgs.append(role(content=entry["content"]))
        self._save_debug_messages(
            [{"role": m.type, "content": m.content} for m in msgs],
            "world_builder_chat", "chat_request"
        )
        return self._invoke(msgs).content

    @staticmethod
    def _foundation(synopsis: str = "", world: str = "") -> Optional[str]:
        """The parts of the book that are already decided, as a system message for the
        world and character steps, so they build on the synopsis instead of inventing anew."""
        parts = []
        if (synopsis or "").strip():
            parts.append(f"=== STORY SYNOPSIS (already decided) ===\n{synopsis.strip()}")
        if (world or "").strip():
            parts.append(f"=== WORLD SETTING (already decided) ===\n{world.strip()}")
        if not parts:
            return None
        return (
            "\n\n".join(parts)
            + "\n\nBuild on these documents. Keep every name (people, places, ships, institutions), "
            "relationship and fact they establish exactly as written; do not rename anything or "
            "replace it with something new. Only add what is missing."
        )

    def generate_chat_response_world_stream(self, chat_history, topic, user_message, synopsis=""):
        """Streaming chat for world building."""
        return self._chat_stream(
            "world_builder_chat", chat_history, user_message,
            "chat_stream_request",
            extra_system_context=self._foundation(synopsis),
        )

    # ------------------------------------------------------------------
    # Synopsis chat (streaming)
    # ------------------------------------------------------------------
    def generate_chat_response_synopsis_stream(self, chat_history, topic, user_message):
        """Streaming chat for synopsis building."""
        return self._chat_stream(
            "story_synopsis_chat", chat_history, user_message,
            "chat_synopsis_stream_request"
        )

    def generate_final_synopsis_stream(self, chat_history, topic):
        """Generate final synopsis from chat history (streaming)."""
        msgs = [SystemMessage(content=self.system_prompts["story_planner"])]

        for message in chat_history:
            if message["role"] == "user":
                msgs.append(HumanMessage(content=message["content"]))
            else:
                msgs.append(AIMessage(content=message["content"]))

        msgs.append(HumanMessage(content=(
            f"Based on our conversation about '{topic}', please create a comprehensive and detailed "
            "synopsis. Extract the genre, premise, and ending, and then generate the full synopsis "
            "in a traditional three-act structure. This will be the final synopsis for the book."
        )))

        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, "story_planner", "final_synopsis_stream_request")

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, "story_planner", "final_synopsis_stream_response")

    # ------------------------------------------------------------------
    # Final world settings
    # ------------------------------------------------------------------
    def generate_final_world(self, chat_history, topic) -> str:
        """Generate final world setting (non-streaming)."""
        msgs = [
            SystemMessage(content="""You are an expert world-building specialist.
Based on the entire conversation with the user, create a comprehensive, well-structured world setting document.

Format your response as:
WORLD_ELEMENTS:

1. Time period and setting: [detailed description]
2. Major locations: [detailed description of each key location]
3. Cultural/historical elements: [key cultural and historical aspects]
4. Technology/magical elements: [if applicable]
5. Social/political structures: [governments, factions, etc.]
6. Environment and atmosphere: [natural world aspects]

Make this a complete, cohesive reference document that covers all important aspects of the world
mentioned in the conversation. Add necessary details to fill any gaps, while staying true to
everything established in the chat history.
""")
        ]

        for entry in chat_history:
            role = HumanMessage if entry["role"] == "user" else AIMessage
            msgs.append(role(content=entry["content"]))

        msgs.append(HumanMessage(content=(
            f"Please create the final, comprehensive world setting document for my book about "
            f"'{topic}' based on our conversation."
        )))

        self._save_debug_messages(
            [{"role": m.type, "content": m.content} for m in msgs],
            "world_builder_specialist", "final_world_request"
        )

        response = self._invoke(msgs).content
        if "WORLD_ELEMENTS:" not in response:
            response = "WORLD_ELEMENTS:\n\n" + response
        return response

    def generate_final_world_stream(self, chat_history, topic, synopsis=""):
        """Generate final world setting (streaming)."""
        msgs = [SystemMessage(content=self.system_prompts["world_builder"])]

        for message in chat_history:
            if message["role"] == "user":
                msgs.append(HumanMessage(content=message["content"]))
            else:
                msgs.append(AIMessage(content=message["content"]))

        # The decided documents go into the last message: small models follow the final
        # request far more closely than a system message further up.
        foundation = self._foundation(synopsis)
        msgs.append(HumanMessage(content=(foundation + "\n\n" if foundation else "") + (
            "Based on the synopsis and our conversation, create a comprehensive and detailed world "
            "setting for this book. Cover every location the story needs, using the names from the "
            "synopsis. Add sections only for aspects that matter to this story (for example society, "
            "history, technology or magic only if the story involves them). This will be the final "
            "world setting for the book."
        )))

        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, "world_builder", "final_world_stream_request")

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, "world_builder", "final_world_stream_response")

    # ------------------------------------------------------------------
    # World / Character tracking helpers
    # ------------------------------------------------------------------
    def update_world_element(self, element_name: str, description: str) -> None:
        self.world_elements[element_name] = description

    def update_character_development(self, character_name: str, development: str) -> None:
        self.character_developments.setdefault(character_name, []).append(development)

    def get_world_context(self) -> str:
        if not self.world_elements:
            return ""
        elements = ["WORLD ELEMENTS:"]
        for name, desc in self.world_elements.items():
            elements.append(f"\n{name}:\n{desc}")
        return "\n".join(elements)

    def get_character_context(self) -> str:
        if not self.character_developments:
            return ""
        developments = ["CHARACTER DEVELOPMENTS:"]
        for name, devs in self.character_developments.items():
            developments.append(f"\n{name}:")
            for i, dev in enumerate(devs, 1):
                developments.append(f"{i}. {dev}")
        return "\n".join(developments)

    # ------------------------------------------------------------------
    # Character chat
    # ------------------------------------------------------------------
    def generate_chat_response_characters(self, chat_history, world_theme, user_message) -> str:
        """Non-streaming character chat."""
        msgs = [SystemMessage(content=self.system_prompts["character_generator"])]
        msgs.append(SystemMessage(content=f"The book takes place in the following world:\n\n{world_theme}"))
        for message in chat_history:
            role = HumanMessage if message["role"] == "user" else AIMessage
            msgs.append(role(content=message["content"]))
        msgs.append(HumanMessage(content=user_message))

        self._save_debug_messages(
            [{"role": m.type, "content": m.content} for m in msgs],
            "character_generator", "chat_characters_request"
        )
        return self._invoke(msgs).content

    def generate_chat_response_characters_stream(self, chat_history, world_theme, user_message, synopsis=""):
        """Streaming character chat."""
        return self._chat_stream(
            "character_generator", chat_history, user_message,
            "chat_characters_stream_request",
            extra_system_context=self._foundation(synopsis, world_theme),
        )

    def generate_final_characters_stream(self, chat_history, world_theme, num_characters=3, synopsis=""):
        """Generate final character profiles (streaming)."""
        msgs = [SystemMessage(content=self.system_prompts["character_generator"])]

        for message in chat_history:
            if message["role"] == "user":
                msgs.append(HumanMessage(content=message["content"]))
            else:
                msgs.append(AIMessage(content=message["content"]))

        foundation = self._foundation(synopsis, world_theme)
        msgs.append(HumanMessage(content=(foundation + "\n\n" if foundation else "") + (
            "Based on the synopsis, the world and our conversation, create detailed character profiles "
            "for the book: every character the synopsis names, with exactly that name and role, and "
            f"further characters only until there are {num_characters} in total (more if the synopsis "
            "names more). Format each character with Name, Role, Physical Description, Background, "
            "Personality, and Goals/Motivations. This will be the final character list for the book."
        )))

        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, "character_generator", "final_characters_stream_request")

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, "character_generator", "final_characters_stream_response")

    # ------------------------------------------------------------------
    # Outline chat
    # ------------------------------------------------------------------
    def generate_chat_response_outline(self, chat_history, world_theme, characters, synopsis, user_message) -> str:
        """Non-streaming outline chat."""
        msgs = [SystemMessage(content=self.system_prompts["outline_creator_chat"])]
        msgs.append(SystemMessage(content=(
            f"The book takes place in the following world:\n\n{world_theme}\n\n"
            f"The characters include:\n\n{characters}\n\n"
            f"The Story Synopsis is:\n\n{synopsis}"
        )))
        for message in chat_history:
            role = HumanMessage if message["role"] == "user" else AIMessage
            msgs.append(role(content=message["content"]))
        msgs.append(HumanMessage(content=user_message))

        self._save_debug_messages(
            [{"role": m.type, "content": m.content} for m in msgs],
            "outline_creator_chat", "chat_outline_request"
        )
        return self._invoke(msgs).content

    def generate_chat_response_outline_stream(self, chat_history, world_theme, characters, synopsis, user_message):
        """Streaming outline chat."""
        extra = (
            f"The book takes place in the following world:\n\n{world_theme}\n\n"
            f"The characters include:\n\n{characters}\n\n"
            f"The Story Synopsis is:\n\n{synopsis}"
        )
        return self._chat_stream(
            "outline_creator_chat", chat_history, user_message,
            "chat_outline_stream_request",
            extra_system_context=extra,
        )

    def generate_final_outline_stream(self, chat_history, world_theme, characters, synopsis, num_chapters=10):
        """Generate final outline (streaming)."""
        msgs = [SystemMessage(content=self.system_prompts["outline_creator"])]
        msgs.append(SystemMessage(content=(
            f"The book takes place in the following world:\n\n{world_theme}\n\n"
            f"The characters include:\n\n{characters}\n\n"
            f"The Story Synopsis is:\n\n{synopsis}"
        )))

        for message in chat_history:
            if message["role"] == "user":
                msgs.append(HumanMessage(content=message["content"]))
            else:
                msgs.append(AIMessage(content=message["content"]))

        msgs.append(HumanMessage(content=f"""Based on our conversation, please create a detailed {num_chapters}-chapter outline for the book.

CRITICAL REQUIREMENTS:
1. Create EXACTLY {num_chapters} chapters, numbered sequentially from 1 to {num_chapters}
2. NEVER repeat chapter numbers or restart the numbering
3. Follow the exact format specified in your instructions
4. Each chapter must have a unique title and at least 3 specific key events
5. Maintain a coherent story from beginning to end

Format it as a properly structured outline with clear chapter sections and events. This will be the final outline for the book.
"""))

        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, "outline_creator", "final_outline_stream_request")

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, "outline_creator", "final_outline_stream_response")

    # ------------------------------------------------------------------
    # Action beats chat
    # ------------------------------------------------------------------
    def generate_chat_response_action_beats_stream(
        self, chat_history, chapter_summary, world_theme, characters, user_message
    ):
        """Streaming action beats chat."""
        extra = (
            f"Chapter Summary:\n\n{chapter_summary}\n\n"
            f"World:\n\n{world_theme}\n\n"
            f"Characters:\n\n{characters}"
        )
        return self._chat_stream(
            "action_beats_chat", chat_history, user_message,
            "chat_action_beats_stream_request",
            extra_system_context=extra,
        )

    # ------------------------------------------------------------------
    # Continuity checker
    # ------------------------------------------------------------------
    def regenerate_character(self, profile: str = "", other_characters: str = "", synopsis: str = "",
                             world: str = "", instruction: str = "") -> str:
        """One character profile, rewritten (or new when profile is empty), in the generator's format."""
        foundation = self._foundation(synopsis, world) or ""
        others = ""
        if other_characters.strip():
            others = (
                "=== THE OTHER CHARACTERS (stay consistent with them) ===\n"
                f"{other_characters.strip()[:8000]}\n\n"
            )
        wish = instruction.strip()
        if profile.strip():
            task = (
                f"=== CHARACTER TO REWRITE ===\n{profile.strip()}\n\n"
                "Rewrite only this character profile. Keep the name and the role the synopsis gives the "
                "character unless the author asks otherwise. "
                + (f"The author's wish: {wish}" if wish else
                   "Make it more vivid and specific, and consistent with the story.")
            )
        else:
            task = (
                "Create ONE new character that fits this story and does not duplicate the others. "
                + (f"The author's wish: {wish}" if wish else "")
            )
        prompt = (
            f"{foundation}\n\n{others}{task}\n\n"
            "Answer with this one profile only, in the required format, starting with the line "
            "[Name]: and without the CHARACTER_PROFILES: heading or any other text."
        )
        answer = self.generate_content("character_generator", prompt).strip()
        return re.sub(r"(?im)^\s*CHARACTER_PROFILES:\s*$\n?", "", answer).strip()

    def summarize_chapter(self, chapter_number: int, title: str, text: str, characters: str = "") -> str:
        """Summary + established facts of one chapter ("SUMMARY: ... FACTS: ...").
        characters: the character profiles, so names and roles are not mixed up."""
        reference = ""
        if characters.strip():
            # A few thousand characters are enough for names and roles
            reference = f"=== CHARACTER LIST (names and roles only, for reference) ===\n{characters.strip()[:6000]}\n\n"
        prompt = (
            f"{reference}Chapter {chapter_number}: {title}\n\n=== CHAPTER TEXT ===\n{text}\n=== END OF CHAPTER ===\n\n"
            "Write the SUMMARY and FACTS for this chapter in the required format."
        )
        return self.generate_content("chapter_summarizer", prompt)

    def run_continuity_check_stream(
        self, characters: str, world_theme: str, synopsis: str, chapters_content: str, scope_note: str = ""
    ):
        """Run a streaming continuity check across the manuscript.

        scope_note: when the book is checked in parts, says which chapters this part covers
        and may carry summaries of the other chapters.
        """
        note = f"\n=== SCOPE OF THIS CHECK ===\n{scope_note}\n" if scope_note else ""
        prompt = f"""Please analyze the following manuscript for continuity issues.
{note}
=== CHARACTERS ===
{characters if characters else "No character profiles available."}

=== WORLD SETTING ===
{world_theme if world_theme else "No world setting available."}

=== SYNOPSIS ===
{synopsis if synopsis else "No synopsis available."}

=== CHAPTERS ===
{chapters_content if chapters_content else "No chapters available."}

=== END OF MANUSCRIPT ===

Please produce a complete continuity report following your output format guidelines."""
        return self.generate_content_stream("continuity_checker", prompt)

    def fix_continuity_issue(
        self,
        issue_text: str,
        chapters_content: str,
        characters: str,
        world_theme: str,
        synopsis: str,
        feedback: str = "",
    ) -> str:
        """Ask the fixer for FIX blocks resolving ONE issue in the given chapter text.

        feedback: on a retry, what was wrong with the previous answer (e.g. Old Text not found).
        """
        retry = ""
        if feedback:
            retry = f"""

=== YOUR PREVIOUS ANSWER COULD NOT BE APPLIED ===
{feedback}
Copy the Old Text character for character from the CHAPTERS section above and try again."""
        prompt = f"""Fix the following continuity issue by producing FIX blocks.

=== ISSUE ===
{issue_text}

=== REFERENCE DOCUMENTS (cannot be changed — use only as context) ===

CHARACTERS:
{characters if characters else "No character profiles available."}

WORLD SETTING:
{world_theme if world_theme else "No world setting available."}

SYNOPSIS:
{synopsis if synopsis else "No synopsis available."}

=== CHAPTERS (the only text you may change) ===
{chapters_content if chapters_content else "No chapters available."}
=== END OF CHAPTERS ==={retry}

Output only FIX blocks for this one issue, following your output format rules."""
        return self.generate_content("continuity_fixer", prompt)

    # ------------------------------------------------------------------
    # SearXNG research agent
    # ------------------------------------------------------------------
    @staticmethod
    def _searxng_search(searxng_host: str, query: str, timeout: int = 15,
                        language: str = "", engines: str = "") -> list:
        """Query the SearXNG JSON API and return results as a list of dicts.

        Each result dict contains: title, url, content, engine, score, category.
        language: e.g. "de", so engines prefer sources in the book's language.
        engines: comma-separated engine names (e.g. "bing,mojeek"); empty = the
        instance's default engines of the "general" category.
        Returns an empty list on any error.
        """
        host = searxng_host.rstrip("/")
        query_params = {"q": query, "format": "json"}
        if engines:
            query_params["engines"] = engines
        else:
            query_params["categories"] = "general"
        if language:
            query_params["language"] = language
        params = urllib.parse.urlencode(query_params)
        url = f"{host}/search?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OpenTale/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode("utf-8")
            data = json_module.loads(body)
            results = data.get("results", [])
            for engine, reason in data.get("unresponsive_engines") or []:
                BookAgents._search_problems[engine] = reason
            simplified = []
            # Encyclopedia engines (wikipedia, wikidata) answer with an info box: the article's
            # summary, not a normal result. It is the most reliable fact source, so it comes first.
            for box in data.get("infoboxes") or []:
                links = [u.get("url") for u in box.get("urls") or [] if u.get("url")]
                simplified.append({
                    "title": box.get("infobox", ""),
                    "url": box.get("id") or (links[0] if links else ""),
                    "content": box.get("content", ""),
                    "engine": box.get("engine", ""),
                    "score": 0.0,
                    "category": "infobox",
                })
            for r in results:
                simplified.append({
                    "title": r.get("title", ""),
                    "url": r.get("url", ""),
                    "content": r.get("content", ""),
                    "engine": r.get("engine", ""),
                    "score": r.get("score", 0.0),
                    "category": r.get("category", ""),
                })
            return simplified
        except (urllib.error.URLError, urllib.error.HTTPError,
                json_module.JSONDecodeError, OSError, ValueError) as e:
            if BookAgents._debug_instance:
                print(f"[research_agent] SearXNG query failed: {e}")
            return []

    _debug_instance = False
    # engine -> reason, from SearXNG's "unresponsive_engines" (e.g. "CAPTCHA", "too many requests")
    _search_problems: dict = {}

    def research_problem(self) -> str:
        """Why the last search found nothing, for a warning to the user ("" if it found something)."""
        if getattr(self, "_last_result_count", 1):
            return ""
        problems = ", ".join(f"{e} ({r})" for e, r in sorted(BookAgents._search_problems.items()))
        return problems or "—"

    # Inputs of the research steps are trimmed: the model needs the gist, not whole documents
    RESEARCH_WORLD_CHARS = 6000
    RESEARCH_CHARACTERS_CHARS = 4000
    RESEARCH_STORY_CHARS = 8000
    RESEARCH_PREVIOUS_BRIEF_CHARS = 4000
    RESEARCH_RESULTS_PER_QUERY = 5
    RESEARCH_SNIPPET_CHARS = 600
    RESEARCH_INFOBOX_CHARS = 1500
    RESEARCH_TOPICS = 3
    _TOPIC_LINE = re.compile(r"^\s*(?:[-*•]+\s*)?(?:topic|thema|thème|tema)\s*[:：]\s*(.+?)\s*$", re.I)

    @classmethod
    def _split_topics(cls, answer: str) -> tuple:
        """The model's answer without its "Topic: …" lines, and those topics
        (encyclopedia article titles, at most four words each)."""
        rest, topics = [], []
        for line in (answer or "").splitlines():
            m = cls._TOPIC_LINE.match(line)
            if not m:
                rest.append(line)
                continue
            topic = m.group(1).strip().strip('"„“”\'`').strip()
            if topic and len(topic.split()) <= 4 and topic.lower() not in (t.lower() for t in topics):
                topics.append(topic)
        return "\n".join(rest), topics

    @staticmethod
    def _with_encyclopedia(engines: str) -> str:
        """The engine list plus wikipedia for topic searches ("" stays "": the instance default)."""
        if not engines or "wikipedia" in engines.split(","):
            return engines
        return engines + ",wikipedia"

    @staticmethod
    def _trim(text: str, limit: int, keep_end: bool = False) -> str:
        text = (text or "").strip()
        if len(text) <= limit:
            return text
        return ("…" + text[-limit:]) if keep_end else (text[:limit] + "…")

    @staticmethod
    def _parse_queries(answer: str, limit: int = 5) -> list:
        """Queries from the model's answer: one per line, with or without bullets,
        numbers or quotes; headings and empty lines are skipped."""
        queries, seen = [], set()
        for line in (answer or "").splitlines():
            q = re.sub(r"^\s*(?:[-*•]+|\d+[.)])\s*", "", line).strip().strip('"„“”\'`').strip()
            if not q or q.endswith(":") or len(q) > 150:
                continue
            if q.lower() not in seen:
                seen.add(q.lower())
                queries.append(q)
        return queries[:limit]

    @staticmethod
    def _is_relevant(query: str, result: dict) -> bool:
        """A result must mention the query's words: half of its longer words, at least two (or
        all of them when the query has fewer). Search engines answer unknown words (invented
        names) and long queries with unrelated pages, e.g. shops, brands or adverts, which must
        not reach the research brief."""
        words = {w for w in re.findall(r"\w{4,}", query.lower())}
        if not words:
            return True
        text = f"{result.get('title', '')} {result.get('content', '')}".lower()
        hits = sum(1 for w in words if w in text)
        return hits >= min(len(words), max(2, (len(words) + 1) // 2))

    @staticmethod
    def _story_names(characters: str, world_theme: str) -> set:
        """Invented names, lower case, so queries that contain them can be dropped: every word of
        the character names ("[Jana Hollmann]:") and one-word world headings ("## Nordhagen").
        Longer world headings ("[LEUCHTTURM NORDHAGEN]") also hold common words, so they are skipped."""
        names = set()
        for m in re.finditer(r"(?m)^\s*\\?\[([^\]\n\\]{2,60})\\?\]\s*:", characters or ""):
            names.update(re.findall(r"\w{4,}", m.group(1).lower()))
        # World headings: "## Nordhagen", "[LEUCHTTURM NORDHAGEN]:", "**Leuchtturm von Nordhagen**"
        heading = re.compile(r"(?m)^\s*(?:#{1,4}\s+(.+?)|\\?\[([^\]\n]+?)\\?\]\s*:?|\*\*([^*\n]+?)\*\*\s*:?)\s*$")
        counts: dict = {}
        for m in heading.finditer(world_theme or ""):
            text = (m.group(1) or m.group(2) or m.group(3) or "").lower()
            words = re.findall(r"\w{4,}", text)
            if len(words) == 1 and not m.group(3):
                names.add(words[0])  # "## Nordhagen", "[Seewolf]:" name one thing ("**Hafen**" may be generic)
            # "Leuchtturm von Nordhagen": what follows von/of/de is a name
            names.update(re.findall(r"\b(?:von|vom|of|de|du|van|di)\s+(\w{4,})", text))
            for w in set(words):
                counts[w] = counts.get(w, 0) + 1
        # A word in several headings (Dorf Nordhagen, Hafen von Nordhagen) is the setting's own name
        names.update(w for w, c in counts.items() if c >= 2)
        return names

    def search_language(self) -> str:
        """Language code for the search engines ("de" for German), "" if unknown."""
        from config import language_info

        code = language_info(self.language).get("code") or ""
        return code.split("-")[0].lower()

    def _build_research_queries(
        self, chapter_title: str, chapter_outline: str,
        world_theme: str, characters: str, story_so_far: str = ""
    ) -> list:
        """Search queries for the real-world facts a chapter needs (LLM)."""
        system_text = (
            "You plan web searches for a novelist. From a chapter's plan you derive the REAL-WORLD "
            "facts the author needs to write it convincingly: places and landscapes, climate and "
            "weather of the season, professions and their procedures (e.g. police work, medicine, "
            "seafaring), technology and objects, historical period, customs, flora and fauna.\n\n"
            "Rules:\n"
            "- 3 to 5 queries, one per line, nothing else (no numbering, no explanations).\n"
            "- After the queries add 1 to 3 lines 'Topic: <term>': exact titles of existing "
            f"Wikipedia articles in {self.language or 'English'} about the real-world subjects of "
            "the chapter, usually a single noun, e.g. 'Topic: Leuchtturm', 'Topic: Nebelhorn', "
            "'Topic: Gezeiten' (not 'Leuchtturmarchitektur Norddeutschland').\n"
            "- Never search for invented names of characters, places or organisations: replace them "
            "by what they are (an invented North Sea island -> 'Nordseeinsel Winter Alltag').\n"
            "- Short and concrete, like a person types into a search engine (3-8 words).\n"
            f"- Write every query in {self.language or 'English'}: the search engine is set to that "
            "language, so the sources match the book.\n"
            "- Search general real-world topics, never the plot itself: not 'hidden statue with a "
            "message', but 'Steinmetz Inschrift Granit' or 'Leuchtturm Aufbau Innenraum'.\n"
            "- Cover what THIS chapter needs; skip facts the story so far has already settled.\n"
            "- Check every query before answering: would real web pages about exactly this exist? "
            "If it contains a name from the story or describes an event of the plot, rewrite it as "
            "the general topic behind it."
        )
        story = ""
        if (story_so_far or "").strip():
            story = f"Story so far (for context):\n{self._trim(story_so_far, self.RESEARCH_STORY_CHARS, keep_end=True)}\n\n"
        prompt = (
            f"Chapter: {chapter_title}\n\n"
            f"Chapter plan:\n{chapter_outline}\n\n"
            f"{story}"
            f"World setting:\n{self._trim(world_theme, self.RESEARCH_WORLD_CHARS)}\n\n"
            f"Characters:\n{self._trim(characters, self.RESEARCH_CHARACTERS_CHARS)}\n\n"
            "Search queries (one per line), then the Topic lines:"
        )
        msgs = [SystemMessage(content=system_text), HumanMessage(content=prompt)]
        self._save_debug_messages(
            [{"role": "system", "content": system_text}, {"role": "user", "content": prompt}],
            "research_queries", "request",
        )
        # Not localized: the query language is part of the rules above
        self._check_size(msgs)
        response = self.llm.invoke(msgs)
        answer, topics = self._split_topics(response.content)
        queries = self._parse_queries(answer, limit=8)
        names = self._story_names(characters, world_theme)
        def has_name(text):
            return bool(set(re.findall(r"\w{4,}", text.lower())) & names)

        def strip_names(text):
            words = [w for w in text.split() if not has_name(w)]
            return " ".join(words) if len(words) >= 2 else ""

        if names:
            # Queries with story names: drop them, or (if every query has one) cut the names out
            clean = [q for q in queries if not has_name(q)]
            queries = clean or [s for s in (strip_names(q) for q in queries) if s]
            topics = [t for t in topics if not has_name(t)]
        if not topics:
            # The model left out the Topic lines: the first noun-like word of each query
            for q in queries:
                word = next((w for w in re.findall(r"\w{5,}", q) if not w.isdigit()), "")
                if word and word.lower() not in (t.lower() for t in topics):
                    topics.append(word)
        topics = [t for t in topics if t.lower() not in (q.lower() for q in queries)]
        self._last_topics = topics[:self.RESEARCH_TOPICS]
        return queries[:5] + self._last_topics

    def fetch_research_results(
        self, searxng_host: str, chapter_title: str, chapter_outline: str,
        world_theme: str, characters: str, story_so_far: str = "", engines: str = ""
    ) -> list:
        """Build queries and search them in parallel. Every query contributes its best
        results (so the first query does not crowd out the others); duplicates are dropped."""
        from concurrent.futures import ThreadPoolExecutor

        BookAgents._debug_instance = self.debug
        BookAgents._search_problems = {}
        self._last_result_count = 0
        self._last_topics = []
        queries = self._build_research_queries(
            chapter_title, chapter_outline, world_theme, characters, story_so_far
        )
        self._last_queries = queries
        if not queries:
            return []
        topics = set(getattr(self, "_last_topics", []) or [])
        language = self.search_language()

        def encyclopedic(results):
            return [r for r in results
                    if r.get("category") == "infobox" or r.get("engine") in ("wikipedia", "wikidata")]

        def search(query):
            if query not in topics:
                return self._searxng_search(searxng_host, query, language=language, engines=engines)
            # Topics are encyclopedia titles: wikipedia answers them with the article summary.
            # It needs the exact title, so "Tunnel (Bauwerk)" or "Inselleben Nordsee" fall back
            # to their single words ("Tunnel", "Nordsee").
            use = self._with_encyclopedia(engines)
            words = re.findall(r"\w{4,}", re.sub(r"\(.*?\)", " ", query))
            tries = [query] + [w for w in sorted(words, key=len, reverse=True) if w.lower() != query.lower()][:2]
            for attempt in tries:
                found = encyclopedic(self._searxng_search(searxng_host, attempt, language=language, engines=use))
                if found:
                    return found
            return []

        with ThreadPoolExecutor(max_workers=2) as pool:
            per_query = list(pool.map(search, queries))
        all_results, seen_urls = [], set()
        for query, results in zip(queries, per_query):
            taken = 0
            for r in results:
                if taken >= self.RESEARCH_RESULTS_PER_QUERY:
                    break
                if not r["url"] or r["url"] in seen_urls or not (r["content"] or "").strip():
                    continue
                # Topic searches return encyclopedia hits only (see search()); other results
                # must mention the query's words
                if query not in topics and not self._is_relevant(query, r):
                    continue
                seen_urls.add(r["url"])
                limit = self.RESEARCH_INFOBOX_CHARS if r.get("category") == "infobox" else self.RESEARCH_SNIPPET_CHARS
                all_results.append({**r, "query": query, "content": self._trim(r["content"], limit)})
                taken += 1
        self._last_result_count = len(all_results)
        return all_results

    def generate_research_brief(
        self, chapter_title: str, chapter_outline: str,
        world_theme: str, characters: str, search_results: list,
        story_so_far: str = "", previous_brief: str = ""
    ) -> str:
        """Research brief for one chapter from the search results.

        story_so_far: summaries, established facts and the end of the previous chapter, so the
        brief picks up where the story stands (time, place, weather, who is where).
        previous_brief: the research brief of the previous chapter, so facts researched
        there are not contradicted."""
        if search_results:
            results_text = "\n---\n".join(
                f"[{i}] {r['title']}\nSearch: {r.get('query', '')}\nURL: {r['url']}\n{r['content']}"
                for i, r in enumerate(search_results, 1)
            )
        else:
            results_text = ("(No search results: the search engine is unreachable or found nothing. "
                            "Use well-established general knowledge only and mark it as such.)")

        parts = [f"Chapter: {chapter_title}\n\nChapter plan:\n{chapter_outline}"]
        if (story_so_far or "").strip():
            parts.append("=== STORY SO FAR (ends where this chapter begins) ===\n"
                         + self._trim(story_so_far, self.RESEARCH_STORY_CHARS, keep_end=True))
        if (previous_brief or "").strip():
            parts.append("=== RESEARCH BRIEF OF THE PREVIOUS CHAPTER (facts already used) ===\n"
                         + self._trim(previous_brief, self.RESEARCH_PREVIOUS_BRIEF_CHARS))
        parts.append(f"=== WORLD SETTING ===\n{self._trim(world_theme, self.RESEARCH_WORLD_CHARS)}")
        parts.append(f"=== CHARACTERS ===\n{self._trim(characters, self.RESEARCH_CHARACTERS_CHARS)}")
        parts.append(f"=== SEARCH RESULTS ===\n{results_text}\n=== END SEARCH RESULTS ===")
        parts.append("Write the research brief for this chapter, following your output format.")
        prompt = "\n\n".join(parts)

        system_text = prompts.SYSTEM_PROMPTS["research_agent"]
        msgs = [SystemMessage(content=system_text), HumanMessage(content=prompt)]
        self._save_debug_messages(
            [{"role": "system", "content": system_text}, {"role": "user", "content": prompt}],
            "research_agent", "request"
        )
        content = self._invoke(msgs).content

        if self.debug:
            response_path = os.path.join(PROMPT_DEBUGGING_DIR, "research_agent_response.txt")
            with open(response_path, "w", encoding="utf-8") as f:
                f.write(content)
        return content

    def generate_final_action_beats_stream(
        self, chat_history, chapter_summary, world_theme, characters, num_beats
    ):
        """Generate final action beats (streaming)."""
        msgs = [SystemMessage(content=self.system_prompts["action_beats_generator"])]
        msgs.append(SystemMessage(content=(
            f"Chapter Summary:\n\n{chapter_summary}\n\n"
            f"World:\n\n{world_theme}\n\n"
            f"Characters:\n\n{characters}"
        )))

        for message in chat_history:
            if message["role"] == "user":
                msgs.append(HumanMessage(content=message["content"]))
            else:
                msgs.append(AIMessage(content=message["content"]))

        msgs.append(HumanMessage(content=(
            f"Based on our conversation, please generate {num_beats} highly detailed action beats "
            "for the chapter. Ensure proper nouns are used instead of pronouns."
        )))

        raw_msgs = [{"role": m.type, "content": m.content} for m in msgs]
        self._save_debug_messages(raw_msgs, "action_beats_generator", "final_action_beats_stream_request")

        stream = self._stream(msgs)
        if not self.debug:
            return stream
        return self._wrap_stream_for_debug(stream, "action_beats_generator", "final_action_beats_stream_response")
