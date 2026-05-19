# browser-use Architecture

> How agents, tools, and browser automation work together.

browser-use is an async Python >= 3.11 library that wires LLMs to Chrome via the Chrome DevTools Protocol (CDP). An AI agent observes the page, decides what to do, and dispatches actions through an event bus to watchdog services that execute CDP commands. The cycle repeats until the task is done.

**Execution modes:** Python library import, CLI (`bu`), local API server, MCP server, MCP client.

---

## Table of Contents

1. [High-Level Architecture](#1-high-level-architecture)
2. [Agent System](#2-agent-system)
3. [Tool System](#3-tool-system)
4. [Browser Session & CDP](#4-browser-session--cdp)
5. [Watchdog Services](#5-watchdog-services)
6. [DOM Service](#6-dom-service)
7. [LLM Integration](#7-llm-integration)
8. [Event System](#8-event-system)
9. [MCP Integration](#9-mcp-integration)
10. [API Server](#10-api-server)
11. [CLI](#11-cli)

---

## 1. High-Level Architecture

```mermaid
graph TB
    User["User / API / MCP Client"]
    Agent["Agent<br/>(Orchestrator)"]
    MM["MessageManager<br/>(Conversation History)"]
    Tools["Tools<br/>(Action Registry)"]
    LLM["LLM Provider<br/>(OpenAI / Anthropic / Google / ...)"]
    Session["BrowserSession<br/>(CDP Manager)"]
    EventBus["Event Bus<br/>(bubus)"]
    Watchdogs["12 Watchdog Services"]
    DOM["DomService<br/>(DOM Processing)"]
    CDP["Chrome via CDP"]

    User --> Agent
    Agent --> MM
    Agent --> LLM
    Agent --> Tools
    MM -->|"browser state"| Session
    Tools -->|"dispatch events"| EventBus
    EventBus --> Watchdogs
    Watchdogs --> Session
    Session --> CDP
    Watchdogs -->|"DOMWatchdog"| DOM
    DOM --> CDP
    LLM -.->|"AgentOutput (actions)"| Agent
```

### Core Loop

1. **Agent** asks `BrowserSession` for current page state (`BrowserStateSummary`)
2. **MessageManager** assembles an LLM prompt with browser state, history, and context
3. **LLM** returns an `AgentOutput` containing one or more actions
4. **Tools** dispatches each action as an event on the **event bus**
5. A **watchdog** handles the event by executing CDP commands against **Chrome**
6. The watchdog returns an `ActionResult` — loop back to step 1

### Source Layout

```
browser_use/
├── agent/           # Agent orchestrator, prompts, message management
├── browser/         # BrowserSession, BrowserProfile, events, 12 watchdogs
├── tools/           # Action registry, tool implementations, selector capture
├── dom/             # DOM snapshot processing, serialization, accessibility tree
├── llm/             # LLM provider abstraction (15+ providers)
├── mcp/             # MCP server and client modes
├── skill_cli/       # Fast CLI (<50ms startup)
├── code_use/        # CodeAgent (Jupyter-like execution)
├── actor/           # Low-level CDP action primitives
├── filesystem/      # File system operations for agents
├── skills/          # User-defined skill system
├── tokens/          # Token counting and cost estimation
├── sync/            # Cloud sync (history, sessions)
└── integrations/    # Third-party integrations (Gmail, etc.)
```

---

## 2. Agent System

**Source:** `browser_use/agent/`

The `Agent` class is the main orchestrator. It accepts a task, an LLM, and an optional `BrowserSession`, then runs a step loop until the task is complete or limits are reached.

### 2.1 Step Lifecycle

```mermaid
sequenceDiagram
    participant User
    participant Agent
    participant MM as MessageManager
    participant LLM
    participant Tools
    participant Bus as EventBus

    User->>Agent: run(max_steps)
    loop Each Step
        Agent->>MM: prepare_context()
        MM->>Agent: BrowserStateSummary + messages
        Agent->>LLM: ainvoke(messages, AgentOutput)
        LLM-->>Agent: AgentOutput{actions}
        loop Each Action
            Agent->>Tools: multi_act(actions)
            Tools->>Bus: dispatch(ActionEvent)
            Bus-->>Tools: ActionResult
        end
        Agent->>Agent: post_process (loop detection, plan update)
    end
    Agent-->>User: AgentHistoryList
```

**Key methods on `Agent`:**

| Method | Purpose |
|--------|---------|
| `run(max_steps)` | Main entry point. Loops `step()` until done, failed, or limit reached. |
| `step()` | Single iteration: prepare context → LLM call → execute actions → post-process. |
| `_prepare_context()` | Gets `BrowserStateSummary`, rebuilds action models for current URL. |
| `_get_next_action()` | Calls `llm.ainvoke()` with retry/fallback. Validation errors re-submitted to LLM. |
| `_execute_actions()` | Calls `Tools.multi_act()`. Stops on `terminates_sequence` or URL change. |
| `_post_process()` | Download tracking, plan update, loop detection, budget warnings. |
| `run_sync()` | Synchronous wrapper around `run()`. |

### 2.2 Agent Configuration (`AgentSettings`)

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `use_vision` | `bool \| Literal['auto']` | `True` | Include screenshots in LLM context |
| `vision_detail_level` | `Literal['auto','low','high']` | `'auto'` | Image detail level for vision |
| `max_failures` | `int` | `5` | Max consecutive failures before stopping |
| `max_actions_per_step` | `int` | `5` | Max actions per LLM response |
| `use_thinking` | `bool` | `True` | Include thinking field in LLM schema |
| `flash_mode` | `bool` | `False` | Minimal schema (memory + action only) |
| `use_judge` | `bool` | `True` | Post-run LLM evaluation |
| `enable_planning` | `bool` | `True` | Enable plan tracking |
| `planning_replan_on_stall` | `int` | `3` | Steps without progress before replanning |
| `planning_exploration_limit` | `int` | `5` | Max exploration steps before requiring plan |
| `loop_detection_enabled` | `bool` | `True` | Detect and break action loops |
| `loop_detection_window` | `int` | `20` | Rolling window for loop detection |
| `max_clickable_elements_length` | `int` | `40000` | Truncate DOM element list beyond this |
| `page_extraction_llm` | `BaseChatModel \| None` | `None` | Separate LLM for extract action |
| `llm_timeout` | `int` | `60` | Seconds before LLM call times out |
| `step_timeout` | `int` | `180` | Seconds before entire step times out |
| `final_response_after_failure` | `bool` | `True` | Attempt final response on failure |
| `save_conversation_path` | `str \| Path \| None` | `None` | Save full conversation to file |
| `generate_gif` | `bool \| str` | `False` | Generate GIF from screenshots |
| `override_system_message` | `str \| None` | `None` | Replace system prompt entirely |
| `extend_system_message` | `str \| None` | `None` | Append to system prompt |
| `include_attributes` | `list[str] \| None` | defaults | HTML attributes to include in DOM representation |
| `max_history_items` | `int \| None` | `None` | Limit history items in LLM context |
| `ground_truth` | `str \| None` | `None` | Expected answer for judge evaluation |
| `calculate_cost` | `bool` | `False` | Track token usage and cost |
| `include_tool_call_examples` | `bool` | `False` | Include tool call examples in prompt |

### 2.3 LLM Output Schema (`AgentOutput`)

The LLM returns structured JSON matching this schema:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `thinking` | `str \| None` | No | Internal reasoning (removed in no-thinking/flash modes) |
| `evaluation_previous_goal` | `str \| None` | Yes | Assessment of previous step's outcome |
| `memory` | `str \| None` | Yes | Persistent memory across steps |
| `next_goal` | `str \| None` | Yes | What to do next |
| `current_plan_item` | `int \| None` | No | Index of current plan step |
| `plan_update` | `list[str] \| None` | No | Updated plan steps |
| `action` | `list[ActionModel]` | Yes | One or more actions to execute (min 1) |

**Schema variants:**
- **Standard:** All fields above
- **No-thinking:** Removes `thinking` field
- **Flash mode:** Only `memory` and `action` required; removes `evaluation_previous_goal`, `next_goal`, `current_plan_item`, `plan_update`

### 2.4 Message Management

`MessageManager` (`browser_use/agent/message_manager/`) assembles the per-step LLM prompt and manages conversation history.

**Per-step `UserMessage` sections:**

| Section | Content |
|---------|---------|
| `<agent_history>` | Previous steps: evaluations, memory, goals, action results |
| `<agent_state>` | User request, file system state, plan, sensitive data placeholders, step info |
| `<browser_state>` | Current URL, open tabs, interactive elements list, scroll position |
| `<read_state>` | Extraction results from previous steps |
| `<page_specific_actions>` | Domain-restricted actions available for current URL |
| Screenshots | Page screenshot (if vision enabled) |

**Message compaction** (`MessageCompactionSettings`):

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | `bool` | `True` | Enable compaction |
| `compact_every_n_steps` | `int` | `15` | Steps between compaction checks |
| `trigger_char_count` | `int \| None` | `None` | Char threshold (default 40000) |
| `keep_last_items` | `int` | `6` | Recent items to preserve |
| `summary_max_chars` | `int` | `6000` | Max chars for compaction summary |
| `compaction_llm` | `BaseChatModel \| None` | `None` | Separate LLM for summarization |

When both the step interval and character threshold are exceeded, the message manager calls the LLM to summarize older history items into a `<compacted_memory>` block, keeping only the first and last N items.

### 2.5 System Prompt Selection

9 markdown prompt variants in `browser_use/agent/system_prompts/`:

| File | When Used |
|------|-----------|
| `system_prompt.md` | Default |
| `system_prompt_browser_use.md` | browser-use fine-tuned model |
| `system_prompt_browser_use_flash.md` | Fine-tuned + flash mode |
| `system_prompt_flash_anthropic.md` | Flash mode + Anthropic |
| `system_prompt_flash.md` | Flash mode (generic) |
| `system_prompt_no_thinking.md` | No-thinking mode |
| Others | Provider/mode-specific variants |

Selection logic in `browser_use/agent/prompts.py` checks: is it a browser-use fine-tuned model → flash mode → no-thinking → provider-specific → default.

### 2.6 Loop Detection

`ActionLoopDetector` tracks a rolling window of action hashes and page fingerprints:

- **Action hash:** SHA-256 of serialized action parameters
- **Page fingerprint:** URL + interactive element count + text content hash
- When consecutive identical actions or stagnant page fingerprints exceed a threshold, generates a nudge message asking the LLM to try a different approach

### 2.7 Key Models

**`ActionResult`** — returned by every tool execution:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `is_done` | `bool \| None` | `False` | Task completion signal |
| `success` | `bool \| None` | `None` | Only valid when `is_done=True` |
| `error` | `str \| None` | `None` | Error message (always stored in long-term memory) |
| `extracted_content` | `str \| None` | `None` | Extracted page content |
| `long_term_memory` | `str \| None` | `None` | Content always kept in agent memory |
| `include_extracted_content_only_once` | `bool` | `False` | Show in read_state once, then discard |
| `images` | `list[dict] \| None` | `None` | `[{"name": "file.jpg", "data": "base64"}]` |
| `attachments` | `list[str] \| None` | `None` | Files to display in done message |
| `metadata` | `dict \| None` | `None` | Observability data (selectors, coordinates) |

**`AgentHistoryList`** — trace of all steps:
- `final_result()` — last `ActionResult` where `is_done=True`
- `is_done()` / `is_successful()` — completion status
- `action_names()` — list of all action names taken
- `screenshots()` — all captured screenshots

**`JudgementResult`** — post-run LLM evaluation:

| Field | Type | Description |
|-------|------|-------------|
| `verdict` | `bool` | Did the agent succeed? |
| `reasoning` | `str \| None` | Explanation |
| `failure_reason` | `str \| None` | Why it failed |
| `impossible_task` | `bool` | Was the task impossible? |
| `reached_captcha` | `bool` | Blocked by CAPTCHA? |

---

## 3. Tool System

**Source:** `browser_use/tools/`

### 3.1 Registry Pattern

Tools are registered via the `@registry.action()` decorator:

```python
@registry.action(
    description="Click element by index.",
    param_model=ClickElementActionIndexOnly,
    terminates_sequence=False,
    domains=None,  # available on all URLs; use ["*.github.com"] to restrict
)
async def click(params, browser_session, ...):
    ...
```

**`Registry.create_action_model()`** dynamically builds a `Union[Action1, Action2, ...]` type that becomes the LLM's JSON schema. Actions are filtered by `domains` against the current page URL.

**Auto-injected parameters** — these are provided by the registry at call time, never by the LLM:

| Parameter | Type | Source |
|-----------|------|--------|
| `context` | `Any` | `Agent(context=...)` |
| `browser_session` | `BrowserSession` | Current session |
| `page_url` | `str` | Current page URL |
| `cdp_client` | `CDPClient` | Active CDP connection |
| `page_extraction_llm` | `BaseChatModel` | LLM for extract actions |
| `file_system` | `FileSystem` | Agent file system |
| `available_file_paths` | `list[str]` | Files the agent can access |
| `has_sensitive_data` | `bool` | Whether sensitive data exists for input actions |
| `extraction_schema` | `dict` | Schema for structured extraction |

### 3.2 Full Action Reference

#### Navigation Actions

**`search`** — Web search via search engine
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `query` | `str` | required | Search query |
| `engine` | `str` | `'duckduckgo'` | `duckduckgo`, `google`, or `bing` |

Terminates sequence: **Yes**. Dispatches `NavigateToUrlEvent`.

---

**`navigate`** — Direct URL navigation
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `url` | `str` | required | URL to navigate to |
| `new_tab` | `bool` | `False` | Open in new tab |

Terminates sequence: **Yes**. Dispatches `NavigateToUrlEvent`.

---

**`go_back`** — Browser back button
| Parameter | Type | Default |
|-----------|------|---------|
| `description` | `str \| None` | `None` |

Terminates sequence: **Yes**. Dispatches `GoBackEvent`.

---

**`switch`** — Switch browser tab
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `tab_id` | `str` | required | 4-character tab ID from browser state |

Terminates sequence: **Yes**. Dispatches `SwitchTabEvent`.

---

**`close`** — Close browser tab
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `tab_id` | `str` | required | 4-character tab ID |

Terminates sequence: **No**. Dispatches `CloseTabEvent`.

#### Interaction Actions

**`click`** — Click an element

*Index-only mode* (default):
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int` | required | Element index from browser state (>= 1) |

*Coordinate mode* (when `coordinate_clicking=True`):
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int \| None` | `None` | Element index |
| `coordinate_x` | `int \| None` | `None` | Viewport X coordinate |
| `coordinate_y` | `int \| None` | `None` | Viewport Y coordinate |

Terminates sequence: **No**. Dispatches `ClickElementEvent` or `ClickCoordinateEvent`.

---

**`input`** — Type text into an element
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int` | required | Element index (>= 0) |
| `text` | `str` | required | Text to type |
| `clear` | `bool` | `True` | Clear existing content first |

Terminates sequence: **No**. Dispatches `TypeTextEvent`. Detects autocomplete fields for post-input delay.

---

**`send_keys`** — Send keyboard input
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `keys` | `str` | required | Keys or shortcuts (e.g., `Escape`, `Enter`, `Control+a`) |

Terminates sequence: **No**. Dispatches `SendKeysEvent`.

---

**`upload_file`** — Upload a file
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int` | required | File input element index |
| `path` | `str` | required | File path to upload |

Terminates sequence: **No**. Dispatches `UploadFileEvent`.

---

**`scroll`** — Scroll page or element
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `down` | `bool` | `True` | True = scroll down, False = scroll up |
| `pages` | `float` | `1.0` | 0.5 = half page, 1 = full page, 10 = jump to top/bottom |
| `index` | `int \| None` | `None` | Element index to scroll within (None = scroll page) |

Terminates sequence: **No**. Dispatches `ScrollEvent`. Multi-page scrolls use 0.15s delays.

---

**`find_text`** — Scroll to visible text
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `text` | `str` | required | Text to find and scroll to |

Terminates sequence: **No**. Dispatches `ScrollToTextEvent`.

---

**`wait`** — Pause execution
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `seconds` | `int` | `3` | Seconds to wait (max 30) |

Terminates sequence: **No**.

#### Dropdown Actions

**`dropdown_options`** — Get options from a `<select>` element
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int` | required | Select element index |

Terminates sequence: **No**. Dispatches `GetDropdownOptionsEvent`.

---

**`select_dropdown`** — Select an option from a `<select>` element
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | `int` | required | Select element index |
| `text` | `str` | required | Exact text/value to select |

Terminates sequence: **No**. Dispatches `SelectDropdownOptionEvent`.

#### Extraction & Search Actions

**`extract`** — LLM-based content extraction from page
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `query` | `str` | required | What to extract |
| `extract_links` | `bool` | `False` | Include URLs in extraction |
| `start_from_char` | `int` | `0` | Start position for long pages |
| `output_schema` | `dict \| None` | `None` | JSON Schema for structured extraction |

Terminates sequence: **No**. Uses `page_extraction_llm` or main LLM to extract content from page markdown.

---

**`search_page`** — Text/regex search within current page (zero LLM cost)
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pattern` | `str` | required | Text or regex pattern |
| `regex` | `bool` | `False` | Treat pattern as regex |
| `case_sensitive` | `bool` | `False` | Case-sensitive matching |
| `context_chars` | `int` | `150` | Characters of surrounding context per match |
| `css_scope` | `str \| None` | `None` | CSS selector to limit search scope |
| `max_results` | `int` | `25` | Max matches to return |

Terminates sequence: **No**. Executes JS `Runtime.evaluate` in browser.

---

**`find_elements`** — CSS selector query (zero LLM cost)
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `selector` | `str` | required | CSS selector |
| `attributes` | `list[str] \| None` | `None` | Attributes to extract (e.g., `["href", "src"]`) |
| `max_results` | `int` | `50` | Max elements to return |
| `include_text` | `bool` | `True` | Include text content |

Terminates sequence: **No**. Executes JS `Runtime.evaluate` in browser.

---

**`read_long_content`** — Intelligent chunked reading
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `goal` | `str` | required | What to look for |
| `source` | `str` | `'page'` | `"page"` for current page, or a file path |
| `context` | `str` | `''` | Additional task context |

Terminates sequence: **No**.

#### Screenshot Action

**`screenshot`** — Capture viewport screenshot
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `file_name` | `str \| None` | `None` | Save to file; otherwise included in next observation |

Terminates sequence: **No**.

#### File System Actions

**`write_file`** — Write content to a file
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `file_name` | `str` | required | File path |
| `content` | `str` | required | Content to write |
| `append` | `bool` | `False` | Append instead of overwrite |
| `trailing_newline` | `bool` | `True` | Add trailing newline |
| `leading_newline` | `bool` | `False` | Add leading newline |

Terminates sequence: **No**.

---

**`replace_file`** — String replacement in a file
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `file_name` | `str` | required | File path |
| `old_str` | `str` | required | Text to find |
| `new_str` | `str` | required | Replacement text |

Terminates sequence: **No**.

---

**`read_file`** — Read a file (text, PDF, DOCX, or image)
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `file_name` | `str` | required | File path |

Terminates sequence: **No**.

#### Completion Actions

**`done`** — Signal task completion
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `text` | `str` | required | Final message in requested format |
| `success` | `bool` | `True` | Whether the task succeeded |
| `files_to_display` | `list[str] \| None` | `[]` | Files to show in completion message |

Terminates sequence: **Yes**. Returns `ActionResult(is_done=True)`.

---

**`structured_output`** — Return structured data (only when `output_model_schema` is configured)
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `data` | `T` | required | Data matching the configured schema |
| `success` | `bool` | `True` | Whether the task succeeded |

Terminates sequence: **Yes**. Validates against the Pydantic model.

#### JavaScript Evaluation

**`evaluate`** — Execute JavaScript in the browser
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `code` | `str` | required | JavaScript code to execute |

Terminates sequence: **Yes**.

#### Dynamic Skill Actions

Skills registered via `Agent(skill_ids=[...])` are dynamically added as actions with generated names and parameter models.

### 3.3 Sensitive Data Handling

Sensitive data is injected via `Agent(sensitive_data={...})`:

```python
# Global secrets
sensitive_data = {"api_key": "sk-..."}

# Domain-scoped secrets
sensitive_data = {
    "github.com": {"token": "ghp_..."},
    "example.com": {"password": "secret"}
}
```

In the LLM prompt, values appear as `<secret>key_name</secret>` tags. Before execution, the tools service replaces tags with actual values, scoped to the current domain.

**TOTP support:** Values starting with `totp:` are treated as TOTP seeds and generate live 6-digit codes at execution time.

### 3.4 Selector Capture

`browser_use/tools/selector_capture.py` generates CSS and Playwright selectors from `EnhancedDOMTreeNode` after click/input actions. These selectors appear in `ActionResult.metadata['element_selector']` and are exposed through the API server's step response.

---

## 4. Browser Session & CDP

**Source:** `browser_use/browser/session.py`, `browser_use/browser/profile.py`

### 4.1 BrowserProfile

`BrowserProfile` configures how the browser launches and behaves. All fields can be passed directly to `BrowserSession()` (flat API).

**Core configuration:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `cdp_url` | `str \| None` | `None` | Connect to existing browser via CDP URL |
| `is_local` | `bool` | `False` | Local browser instance |
| `use_cloud` | `bool` | `False` | Use browser-use cloud service |
| `executable_path` | `str \| Path \| None` | `None` | Chrome binary path |
| `headless` | `bool \| None` | `None` | Headless mode |
| `channel` | `BrowserChannel \| None` | `None` | `chromium`, `chrome`, `msedge`, etc. |
| `user_data_dir` | `str \| Path \| None` | auto temp dir | Browser profile directory |
| `proxy` | `ProxySettings \| None` | `None` | Proxy settings (server, bypass, username, password) |
| `args` | `list[str]` | `[]` | Extra Chrome CLI args (must start with `--`) |

**Security:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `disable_security` | `bool` | `False` | Disable browser security features |
| `allowed_domains` | `list[str] \| set[str] \| None` | `None` | Navigation whitelist (supports `*.domain.com` patterns) |
| `prohibited_domains` | `list[str] \| set[str] \| None` | `None` | Navigation blacklist |
| `block_ip_addresses` | `bool` | `False` | Block all IP-based URLs |

**Display & interaction:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `viewport` | `ViewportSize \| None` | `None` | Viewport size `{width, height}` |
| `window_size` | `ViewportSize \| None` | `None` | Window size when headed |
| `window_position` | `ViewportSize \| None` | `{0, 0}` | Window position |
| `device_scale_factor` | `float \| None` | `None` | DPI scaling |
| `highlight_elements` | `bool` | `True` | Highlight interactive elements on page |
| `paint_order_filtering` | `bool` | `True` | Filter overlapping elements by paint order |
| `demo_mode` | `bool` | `False` | Side panel with streaming agent logs |

**Timing:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `minimum_wait_page_load_time` | `float` | `0.25` | Min seconds before capturing page state |
| `wait_for_network_idle_page_load_time` | `float` | `0.5` | Wait for network idle |
| `wait_between_actions` | `float` | `0.1` | Delay between actions |

**Downloads & recording:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `downloads_path` | `str \| Path \| None` | auto temp dir | Download directory |
| `auto_download_pdfs` | `bool` | `True` | Auto-download PDFs |
| `record_video_dir` | `Path \| None` | `None` | Video recording output directory |
| `record_har_path` | `str \| Path \| None` | `None` | HAR recording output path |
| `traces_dir` | `str \| Path \| None` | `None` | Playwright trace output |

**Extensions & permissions:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enable_default_extensions` | `bool` | `True` | uBlock Origin, cookie handler, ClearURLs |
| `permissions` | `list[str]` | `['clipboardReadWrite', 'notifications']` | Browser permissions |
| `accept_downloads` | `bool` | `True` | Allow downloads |

**Iframes:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `cross_origin_iframes` | `bool` | `True` | Process cross-origin iframes |
| `max_iframes` | `int` | `100` | Max iframe documents |
| `max_iframe_depth` | `int` | `5` | Max iframe recursion depth |

### 4.2 Session Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Created: BrowserSession()
    Created --> Starting: start()
    Starting --> Watchdogs: BrowserStartEvent → attach_all_watchdogs()
    Watchdogs --> Launching: BrowserLaunchEvent (local)
    Watchdogs --> CloudConnect: Cloud CDP URL
    Launching --> Connecting: BrowserLaunchResult.cdp_url
    CloudConnect --> Connecting: cloud cdp_url
    Connecting --> Connected: BrowserConnectedEvent
    Connected --> Connected: Actions / Navigation
    Connected --> Stopping: stop()
    Stopping --> Stopped: BrowserStoppedEvent
    Connected --> Killed: kill()
    Killed --> [*]
    Stopped --> [*]
```

### 4.3 Key Methods

| Method | Description |
|--------|-------------|
| `start()` | Dispatch `BrowserStartEvent`, attach watchdogs, connect CDP |
| `stop()` | Save storage state, dispatch `BrowserStopEvent`, reset |
| `kill()` | Force terminate without saving |
| `get_browser_state_summary(include_screenshot, cached)` | Dispatch `BrowserStateRequestEvent`, return current page state |
| `take_screenshot()` | CDP screenshot with optional LLM resize |
| `get_tabs()` | Return `list[TabInfo]` from session manager |
| `get_element_by_index(index)` | Look up `EnhancedDOMTreeNode` from cached selector map |
| `get_or_create_cdp_session(target_id, focus)` | Pool-managed CDP session with focus tracking |
| `from_system_chrome(profile_directory)` | Class method: auto-detect Chrome and use real profile |

### 4.4 CDP Connection

`BrowserSession` manages CDP through `cdp-use`:

- **Root `CDPClient`** — single WebSocket connection to Chrome
- **`SessionManager`** — pools `Target` and `CDPSession` objects
- **`agent_focus_target_id`** — tracks which tab the agent is interacting with
- CDP calls use typed interfaces: `cdp_client.send.DOMSnapshot.captureSnapshot(...)`, `cdp_client.send.Input.dispatchMouseEvent(...)`, etc.
- Event registration: `cdp_client.register.Browser.downloadWillBegin(callback)`

### 4.5 Navigation Flow

```mermaid
sequenceDiagram
    participant Tools
    participant Bus as EventBus
    participant Session as BrowserSession

    Tools->>Bus: NavigateToUrlEvent(url, new_tab)
    Bus->>Session: on_NavigateToUrlEvent
    alt new_tab = true
        Session->>Session: Create new tab
    end
    Session->>Bus: SwitchTabEvent(target_id)
    Session->>Bus: NavigationStartedEvent
    Session->>Session: _navigate_and_wait(url)
    Note right of Session: Poll CDP lifecycle events<br/>(networkIdle or load)<br/>timeout 2-4s
    Session->>Bus: NavigationCompleteEvent
    Session->>Bus: AgentFocusChangedEvent
```

---

## 5. Watchdog Services

**Source:** `browser_use/browser/watchdogs/`

All watchdogs extend `BaseWatchdog`. On `attach_to_session()`, the base class scans for methods named `on_<EventClassName>` and auto-registers them as event bus handlers.

The handler wrapper adds:
- **CDP disconnect circuit breaker** — skips non-lifecycle events if WebSocket is dead
- **Debug logging** with timing and parent event chain
- **Error recovery** — retries `get_or_create_cdp_session()` on handler failure

### Watchdog Reference

| Watchdog | Events Handled | Purpose |
|----------|---------------|---------|
| **`LocalBrowserWatchdog`** | `BrowserLaunchEvent` | Launches Chrome subprocess via `subprocess.Popen`, returns CDP URL in `BrowserLaunchResult` |
| **`DefaultActionWatchdog`** | All interaction events | Executes CDP commands for click, type, scroll, screenshot, keyboard, dropdown, upload, navigation |
| **`DOMWatchdog`** | `BrowserStateRequestEvent`, `NavigationCompleteEvent` | Calls `DomService.get_serialized_dom_tree()`, captures screenshots, builds `BrowserStateSummary` |
| **`ScreenshotWatchdog`** | `ScreenshotEvent`, `AgentFocusChangedEvent` | Screenshot capture, LLM-specific resize (e.g., 1400x850 for Claude) |
| **`DownloadsWatchdog`** | `DownloadStartedEvent`, `FileDownloadedEvent`, `NavigationCompleteEvent` | PDF auto-download detection, download tracking, file management |
| **`SecurityWatchdog`** | `NavigationCompleteEvent` | Enforces `allowed_domains`/`prohibited_domains`, redirects on violation |
| **`PopupsWatchdog`** | `DialogOpenedEvent`, `NavigationCompleteEvent` | Auto-accepts/dismisses JavaScript dialogs (alert, confirm, prompt), stores messages |
| **`StorageStateWatchdog`** | `BrowserConnectedEvent`, `SaveStorageStateEvent`, `LoadStorageStateEvent` | Loads/saves browser cookies and localStorage for session persistence |
| **`AboutBlankWatchdog`** | `AgentFocusChangedEvent` | Handles empty `about:blank` pages with a DVD screensaver animation |
| **`PermissionsWatchdog`** | `TabCreatedEvent`, `NavigationCompleteEvent` | Auto-grants browser permissions (geolocation, camera, microphone, etc.) |
| **`RecordingWatchdog`** | `BrowserConnectedEvent`, `BrowserStoppedEvent` | Video recording of browser session to file |
| **`HarRecordingWatchdog`** | `BrowserConnectedEvent`, `BrowserStoppedEvent` | HAR (HTTP Archive) recording |

---

## 6. DOM Service

**Source:** `browser_use/dom/`

### 6.1 Snapshot Pipeline

```mermaid
graph LR
    subgraph "4 Parallel CDP Calls"
        A["DOMSnapshot.captureSnapshot()"]
        B["DOM.getDocument(depth=-1)"]
        C["Accessibility.getFullAXTree()"]
        D["Page.getLayoutMetrics()"]
    end

    A --> E["build_snapshot_lookup()"]
    B --> F["_construct_enhanced_node()"]
    C --> F
    D --> E
    E --> F

    F --> G["EnhancedDOMTreeNode Tree"]
    G --> H["DOMTreeSerializer"]
    H --> I["SerializedDOMState"]

    I --> J["selector_map<br/>(index → node)"]
    I --> K["llm_representation<br/>(text for LLM)"]
```

### 6.2 CDP Data Sources

| CDP Call | Data Provided |
|----------|--------------|
| `DOMSnapshot.captureSnapshot()` | Full page snapshot: bounds, computed styles, DOM rects, paint order |
| `DOM.getDocument(depth=-1, pierce=True)` | Full DOM tree including shadow DOM |
| `Accessibility.getFullAXTree()` | Accessibility tree: roles, names, descriptions, ARIA properties |
| `Page.getLayoutMetrics()` | Viewport dimensions, device pixel ratio |
| JS `getEventListeners()` | Elements with JavaScript click listeners |

All 4 CDP calls execute in parallel with a 10-second timeout and one retry.

### 6.3 EnhancedDOMTreeNode

The enriched DOM node produced by merging all CDP data sources:

| Field | Description |
|-------|-------------|
| `node_id`, `backend_node_id` | CDP node identifiers |
| `tag_name`, `attributes` | HTML tag and attributes |
| `snapshot_node` | Bounds, computed styles, scroll rects, client rects |
| `ax_node: EnhancedAXNode` | Accessibility role, name, description, ARIA properties |
| `is_visible: bool` | Computed from CSS (display/visibility/opacity) + viewport intersection |
| `absolute_position: DOMRect` | Absolute page coordinates (accounts for iframe offsets and scroll) |
| `has_js_click_listener: bool` | Whether element has JS click event listeners |
| `content_document` | For iframes: the inner document |
| `shadow_roots` | For shadow DOM elements |
| `children_nodes`, `parent_node` | Tree relationships |
| `hidden_elements_info` | For iframes: elements below the fold with scroll hints |

### 6.4 Serialization

`DOMTreeSerializer.serialize_accessible_elements()` converts the tree into what the LLM sees:

1. **Assigns sequential indices** (1, 2, 3...) to interactive/visible elements
2. **Builds `selector_map`**: `dict[int, EnhancedDOMTreeNode]` for index-to-node lookup
3. **Generates `llm_representation()`**: text lines like `[1] button "Submit" id="submit-btn"`
4. **Paint order filtering** (optional): de-duplicates overlapping elements, keeping only the topmost

The `ClickableElementDetector` determines which elements are interactive based on tag type, ARIA role, event listeners, and CSS cursor properties.

---

## 7. LLM Integration

**Source:** `browser_use/llm/`

### 7.1 BaseChatModel Protocol

```python
@runtime_checkable
class BaseChatModel(Protocol):
    model: str

    @property
    def provider(self) -> str: ...

    @property
    def name(self) -> str: ...  # "{provider}/{model}"

    async def ainvoke(
        self,
        messages: list[BaseMessage],
        output_format: type[T] | None = None,
        session_id: str | None = None,
    ) -> ChatInvokeCompletion[T | str]: ...
```

This is structural subtyping — any object with these attributes works, no inheritance required. `output_format` accepts a Pydantic model class; the LLM returns a validated instance.

### 7.2 Provider Reference

| Provider | Class | Factory String | Notes |
|----------|-------|---------------|-------|
| OpenAI | `ChatOpenAI` | `openai/gpt-4o` | Default for most examples |
| Anthropic | `ChatAnthropic` | — | Claude models; auto-resizes screenshots |
| Google | `ChatGoogle` | `google/gemini-2.5-flash` | Gemini models |
| Azure OpenAI | `ChatAzureOpenAI` | `azure/gpt-4o` | Azure-hosted |
| Groq | `ChatGroq` | — | Fast inference |
| Mistral | `ChatMistral` | `mistral/mistral-large` | — |
| Ollama | `ChatOllama` | — | Local models |
| DeepSeek | `ChatDeepSeek` | — | — |
| Vercel | `ChatVercel` | — | AI SDK |
| OpenRouter | `ChatOpenRouter` | — | Multi-provider routing |
| AWS Bedrock | `ChatAWSBedrock` | — | Via boto3 |
| Cerebras | `ChatCerebras` | `cerebras/llama-3.3-70b` | — |
| Oracle Cloud | `ChatOCIRaw` | `oci/...` | — |
| browser-use | `ChatBrowserUse` | `bu/bu-2-0` | Fine-tuned proprietary model |

**Factory function:** `get_llm_by_name("provider/model")` parses the string and returns the appropriate class instance.

### 7.3 Fallback Logic

`Agent(llm=primary, fallback_llm=fallback)` — automatically switches to the fallback LLM on HTTP status codes: **429** (rate limit), **401/402** (auth), **500-504** (server error).

### 7.4 Screenshot Resizing

When `llm_screenshot_size` is configured (auto-set for Claude Sonnet to 1400x850), screenshots are resized before sending to the LLM. If the LLM returns coordinates (for coordinate clicking), they're scaled back to original viewport dimensions.

---

## 8. Event System

**Source:** `browser_use/browser/events.py`, `bubus` library

### 8.1 How Events Work

The `bubus` event bus is the communication backbone. Key properties:

- **Synchronous dispatch:** `event_bus.dispatch(event)` blocks until the handler completes and returns a result
- **Per-event timeouts:** Each event class has an `event_timeout` field, configurable via environment variable `TIMEOUT_<EventClassName>`
- **Auto-registration:** `BaseWatchdog.attach_to_session()` scans for `on_<EventClassName>` methods and registers them
- **Result retrieval:** `event.event_result()` returns the handler's return value (typed as `BaseEvent[T]`)

### 8.2 Event Catalog

#### Action Events (Agent → Browser)

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `NavigateToUrlEvent` | `url`, `wait_until`, `timeout_ms`, `new_tab` | 15s | Navigate to URL |
| `ClickElementEvent` | `node`, `button` | 15s | Click DOM element |
| `ClickCoordinateEvent` | `coordinate_x`, `coordinate_y`, `button`, `force` | 15s | Click at viewport coordinates |
| `TypeTextEvent` | `node`, `text`, `clear`, `is_sensitive`, `sensitive_key_name` | 60s | Type into element |
| `ScrollEvent` | `direction`, `amount`, `node` | 8s | Scroll page or element |
| `ScrollToTextEvent` | `text`, `direction` | 15s | Find and scroll to text |
| `SendKeysEvent` | `keys` | 60s | Send keyboard input |
| `UploadFileEvent` | `node`, `file_path` | 30s | Upload file to input |
| `SwitchTabEvent` | `target_id` | 10s | Switch browser tab |
| `CloseTabEvent` | `target_id` | 10s | Close tab |
| `GetDropdownOptionsEvent` | `node` | 15s | Get select options |
| `SelectDropdownOptionEvent` | `node`, `text` | 8s | Select option |
| `GoBackEvent` | — | 15s | Browser back |
| `GoForwardEvent` | — | 15s | Browser forward |
| `RefreshEvent` | — | 15s | Refresh page |
| `WaitEvent` | `seconds`, `max_seconds` | 60s | Wait |

#### State Request Events

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `BrowserStateRequestEvent` | `include_dom`, `include_screenshot`, `include_recent_events` | 30s | Request full browser state |
| `ScreenshotEvent` | `full_page`, `clip` | 15s | Capture screenshot |

#### Lifecycle Events

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `BrowserStartEvent` | `cdp_url`, `launch_options` | 30s | Start browser |
| `BrowserStopEvent` | `force` | 45s | Stop browser |
| `BrowserLaunchEvent` | — | 30s | Launch Chrome subprocess |
| `BrowserLaunchResult` | `cdp_url` | — | Result of launch |
| `BrowserKillEvent` | — | 30s | Force kill |
| `BrowserConnectedEvent` | `cdp_url` | 30s | CDP connected |
| `BrowserStoppedEvent` | `reason` | 30s | Browser stopped |

#### State Change Events

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `TabCreatedEvent` | `target_id`, `url` | 30s | New tab created |
| `TabClosedEvent` | `target_id` | 3s | Tab closed |
| `AgentFocusChangedEvent` | `target_id`, `url` | 10s | Agent switched to different tab |
| `TargetCrashedEvent` | `target_id`, `error` | 10s | Tab/target crashed |
| `NavigationStartedEvent` | `target_id`, `url` | 30s | Navigation started |
| `NavigationCompleteEvent` | `target_id`, `url`, `status`, `error_message`, `loading_status` | 30s | Navigation finished |
| `BrowserErrorEvent` | `error_type`, `message`, `details` | 30s | Browser error |

#### Storage Events

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `SaveStorageStateEvent` | `path` | 45s | Save cookies/storage |
| `StorageStateSavedEvent` | `path`, `cookies_count`, `origins_count` | 30s | Storage saved |
| `LoadStorageStateEvent` | `path` | 45s | Load cookies/storage |
| `StorageStateLoadedEvent` | `path`, `cookies_count`, `origins_count` | 30s | Storage loaded |

#### Download Events

| Event | Fields | Timeout | Description |
|-------|--------|---------|-------------|
| `DownloadStartedEvent` | `guid`, `url`, `suggested_filename`, `auto_download` | 5s | Download started |
| `DownloadProgressEvent` | `guid`, `received_bytes`, `total_bytes`, `state` | 5s | Download progress |
| `FileDownloadedEvent` | `guid`, `url`, `path`, `file_name`, `file_size`, `file_type`, `mime_type`, `from_cache`, `auto_download` | 30s | Download complete |

#### UI Events

| Event | Fields | Description |
|-------|--------|-------------|
| `AboutBlankDVDScreensaverShownEvent` | `target_id`, `error` | DVD screensaver on blank page |
| `DialogOpenedEvent` | `dialog_type`, `message`, `url`, `frame_id` | JS dialog opened |

### 8.3 Event Flow Example

End-to-end flow of a click action:

```mermaid
sequenceDiagram
    participant Agent
    participant Tools
    participant Registry
    participant Bus as EventBus
    participant DAW as DefaultActionWatchdog
    participant CDP as Chrome CDP

    Agent->>Tools: multi_act([ClickElementAction(index=3)])
    Tools->>Registry: execute_action('click', {index: 3})
    Registry->>Tools: calls click handler
    Tools->>Bus: dispatch(ClickElementEvent(node=element_3))
    Bus->>DAW: on_ClickElementEvent(event)
    DAW->>CDP: Input.dispatchMouseEvent(type='mousePressed', x, y)
    DAW->>CDP: Input.dispatchMouseEvent(type='mouseReleased', x, y)
    CDP-->>DAW: success
    DAW-->>Bus: ActionResult(metadata={'element_selector': 'button.submit'})
    Bus-->>Tools: event.event_result()
    Tools-->>Agent: ActionResult
```

---

## 9. MCP Integration

**Source:** `browser_use/mcp/`

### 9.1 As MCP Server

`BrowserUseServer` exposes browser automation tools via JSON-RPC over stdio. Launch with:

```bash
uvx browser-use[cli] --mcp
```

**Exposed tools:**

| Tool | Required Params | Optional Params | Description |
|------|----------------|-----------------|-------------|
| `browser_navigate` | `url: string` | `new_tab: bool` | Navigate to URL |
| `browser_click` | `index: int` OR `coordinate_x + coordinate_y` | `new_tab: bool` | Click element |
| `browser_type` | `index: int`, `text: string` | — | Type into element |
| `browser_get_state` | — | `include_screenshot: bool` | Get page state with interactive elements |
| `browser_extract_content` | `query: string` | `extract_links: bool` | Extract content via LLM |
| `browser_get_html` | — | `selector: string` | Get raw HTML |
| `browser_screenshot` | — | `full_page: bool` | Take screenshot (base64) |
| `browser_scroll` | — | `direction: "up"\|"down"` | Scroll page |
| `browser_go_back` | — | — | Navigate back |
| `browser_list_tabs` | — | — | List open tabs |
| `browser_switch_tab` | `tab_id: string` | — | Switch tab |
| `browser_close_tab` | `tab_id: string` | — | Close tab |
| `browser_list_sessions` | — | — | List active sessions |
| `browser_close_session` | `session_id: string` | — | Close session |
| `browser_close_all` | — | — | Close all sessions |
| `retry_with_browser_use_agent` | `task: string` | `max_steps`, `model`, `allowed_domains`, `use_vision` | Autonomous agent fallback |

Session cleanup runs every 120 seconds, evicting sessions inactive beyond `session_timeout_minutes` (default 10).

### 9.2 As MCP Client

`MCPClient` connects to external MCP servers and registers their tools as browser-use actions:

```python
from browser_use.mcp.client import MCPClient

mcp = MCPClient(
    server_name="filesystem",
    command="npx",
    args=["-y", "@anthropic/mcp-server-filesystem", "/tmp"]
)

agent = Agent(
    task="Read the config file",
    llm=llm,
    mcp_clients=[mcp],  # tools auto-registered
)
```

**Key methods:**

| Method | Description |
|--------|-------------|
| `connect()` | Start stdio subprocess, discover tools (10s timeout) |
| `disconnect()` | Signal disconnect, cleanup |
| `register_to_tools(tools, tool_filter, prefix)` | Register MCP tools as browser-use actions |

The client converts each MCP tool's JSON Schema into a Pydantic model and wraps calls to return `ActionResult`.

---

## 10. API Server

**Source:** `api_server.py`

A FastAPI application providing a local drop-in replacement for the browser-use Cloud API (`https://api.browser-use.com/api/v2`).

### 10.1 Endpoints

#### v2 API

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v2/tasks` | Create and start an agent task (async, returns task_id) |
| `GET` | `/api/v2/tasks/{task_id}` | Get task status, output, steps, selectors |
| `PATCH` | `/api/v2/tasks/{task_id}` | Stop a running task |
| `GET` | `/api/v2/tasks` | List tasks (paginated) |
| `POST` | `/api/v2/sessions` | Create a browser session |
| `GET` | `/api/v2/sessions/{session_id}` | Get session info |
| `PATCH` | `/api/v2/sessions/{session_id}` | Stop session |
| `GET` | `/api/v2/sessions` | List sessions |
| `GET` | `/api/v2/billing/account` | Stub (returns 999 credits) |

#### v1 API (Legacy)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v1/run-task` | Run a task |
| `GET` | `/api/v1/task/{task_id}` | Get task details |
| `GET` | `/api/v1/task/{task_id}/status` | Get task status |
| `GET` | `/api/v1/task/{task_id}/screenshot` | Latest screenshot (PNG) |

#### Utility

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Health check |

### 10.2 CreateTaskRequest

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `task` | `str` | required | Task description |
| `llm` | `str \| None` | `"gemini-2.5-flash"` | LLM model name |
| `startUrl` | `str \| None` | `None` | Initial URL |
| `maxSteps` | `int` | `100` | Max agent steps |
| `sessionId` | `str \| None` | `None` | Reuse existing session |
| `secrets` | `dict \| None` | `None` | Sensitive data |
| `allowedDomains` | `list[str] \| None` | `None` | Domain whitelist |
| `highlightElements` | `bool` | `False` | Highlight elements |
| `flashMode` | `bool` | `False` | Flash mode |
| `thinking` | `bool` | `False` | Extended reasoning |
| `vision` | `bool \| str` | `"auto"` | Vision mode |
| `structuredOutput` | `str \| None` | `None` | JSON schema for output |
| `systemPromptExtension` | `str \| None` | `None` | Extra system prompt |

### 10.3 Task Lifecycle

```
started → running → finished | failed | stopped
```

- **In-memory storage** — no persistence across restarts
- **GC loop** — evicts finished tasks after 1 hour (runs every 60 seconds)
- **Agent timeout** — 1200 seconds (20 minutes) hard limit
- **Step response** — includes `selectors` field from `ActionResult.metadata['element_selector']`

### 10.4 Docker Deployment

The `entrypoint.sh` starts:

1. **Xvfb** `:99` at 1920x1080x24 — virtual framebuffer
2. **x11vnc** on port 5900 — VNC server
3. **noVNC** on port 6080 — browser-accessible VNC at `/vnc_lite.html?autoconnect=true`
4. **`python api_server.py`** — the API server

This provides a self-contained deployment where you can hit `http://localhost:8000/api/v2/tasks` and observe the browser live at `http://localhost:6080`.

---

## 11. CLI

**Source:** `browser_use/skill_cli/`

### 11.1 Entry Points

Four aliases all point to the same fast CLI:

```
browser-use  →  browser_use.skill_cli.main:main
browseruse   →  browser_use.skill_cli.main:main
bu           →  browser_use.skill_cli.main:main
browser      →  browser_use.skill_cli.main:main
```

The CLI achieves < 50ms startup by keeping the early path stdlib-only. Heavy imports (the agent, browser session, etc.) only load when needed.

A separate legacy TUI is available at `browser-use-tui`.

### 11.2 Global Flags

| Flag | Short | Default | Description |
|------|-------|---------|-------------|
| `--session` | `-s` | `"default"` | Session name |
| `--browser` | `-b` | mode-dependent | Browser mode |
| `--headed` | — | `False` | Show browser window |
| `--profile` | — | `None` | Browser profile name |
| `--json` | — | `False` | JSON output |
| `--api-key` | — | `None` | browser-use API key |
| `--mcp` | — | — | Run as MCP server |

### 11.3 Commands

#### Browser Control

| Command | Usage | Description |
|---------|-------|-------------|
| `open <url>` | `bu open https://example.com` | Navigate to URL |
| `click <index>` | `bu click 3` | Click element by index |
| `click <x> <y>` | `bu click 100 200` | Click at coordinates |
| `type <text>` | `bu type "hello"` | Type into focused element |
| `input <index> <text>` | `bu input 5 "hello"` | Type into specific element |
| `scroll [up\|down]` | `bu scroll down --amount 500` | Scroll page |
| `back` | `bu back` | Go back |
| `screenshot [path]` | `bu screenshot --full` | Take screenshot |
| `state` | `bu state` | Get browser state |
| `switch <tab>` | `bu switch 2` | Switch to tab |
| `close-tab [tab]` | `bu close-tab` | Close tab |
| `keys <keys>` | `bu keys "Control+a"` | Send keyboard input |
| `select <index> <value>` | `bu select 3 "Option A"` | Select dropdown option |
| `eval <js>` | `bu eval "document.title"` | Execute JavaScript |
| `extract <query>` | `bu extract "get all prices"` | LLM-based extraction |
| `hover <index>` | `bu hover 3` | Hover over element |

#### Agent Tasks

| Command | Usage | Description |
|---------|-------|-------------|
| `run <task>` | `bu run "find cheapest flight" --llm gpt-4o --max-steps 50` | Run autonomous agent |

Agent flags: `--max-steps`, `--llm`, `--flash`, `--thinking`, `--vision/--no-vision`, `--start-url`, `--secret KEY=VALUE`, `--allowed-domain`, `--structured-output`

#### Cookie Management

| Command | Usage |
|---------|-------|
| `cookies get` | `bu cookies get --url https://example.com` |
| `cookies set <name> <value>` | `bu cookies set token abc123 --domain example.com` |
| `cookies clear` | `bu cookies clear` |
| `cookies export <file>` | `bu cookies export cookies.json` |
| `cookies import <file>` | `bu cookies import cookies.json` |

#### Wait Commands

| Command | Usage |
|---------|-------|
| `wait selector <sel>` | `bu wait selector "#loaded" --timeout 5000` |
| `wait text <text>` | `bu wait text "Success" --timeout 10000` |

#### Get Commands

| Command | Usage | Description |
|---------|-------|-------------|
| `get title` | `bu get title` | Page title |
| `get html` | `bu get html --selector "div#main"` | Raw HTML |
| `get text <index>` | `bu get text 3` | Element text |
| `get value <index>` | `bu get value 5` | Input value |
| `get attributes <index>` | `bu get attributes 3` | Element attributes |
| `get bbox <index>` | `bu get bbox 3` | Element bounding box |

#### Infrastructure

| Command | Description |
|---------|-------------|
| `setup` | Configure browser-use (local/remote/full mode) |
| `install` | Install Chromium via Playwright |
| `init` | Generate project template |
| `doctor` | Diagnose common issues |
| `server [status\|stop\|logs]` | Manage persistent session server |
| `sessions` | List active sessions |
| `close [--all]` | Close sessions |

### 11.4 Session Server Architecture

The CLI uses a persistent session server daemon for state continuity between commands:

- **Transport:** Unix socket on Linux/macOS (`/tmp/browser-use-<session>.sock`), TCP on Windows (`127.0.0.1:<port>`)
- **PID files:** `/tmp/browser-use-<session>.pid`
- **Protocol:** JSON-RPC over the socket
- The server keeps a `BrowserSession` alive across CLI invocations, so `bu open`, `bu click`, `bu type` commands share the same browser state
