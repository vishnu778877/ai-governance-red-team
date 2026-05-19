"""Local HTTP API server that mimics the BrowserUse Cloud API.

Exposes the same endpoints as https://api.browser-use.com/api/v2
so tools expecting the cloud API can talk to a local browser-use instance.
"""

import asyncio
import base64
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

load_dotenv()

# SP-09.6.07 — structlog with JSON output for production log scrapers and
# pretty console output in dev. Keeps the standard `logger` name so
# existing call sites don't change shape.
import structlog

_log_level = os.getenv("BROWSER_USE_LOGGING_LEVEL", "info").upper()
logging.basicConfig(level=getattr(logging, _log_level, logging.INFO))
_use_json = os.getenv("LOG_JSON", "0") in ("1", "true", "yes") or _log_level not in ("DEBUG", "INFO")
structlog.configure(
	processors=[
		structlog.contextvars.merge_contextvars,
		structlog.processors.add_log_level,
		structlog.processors.TimeStamper(fmt="iso"),
		(structlog.processors.JSONRenderer() if _use_json else structlog.dev.ConsoleRenderer()),
	],
	wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, _log_level, logging.INFO)),
	logger_factory=structlog.PrintLoggerFactory(),
	cache_logger_on_first_use=True,
)
logger = structlog.get_logger("api_server")

# ── Garbage collection ─────────────────────────────────────────────────────

TASK_TTL_SECONDS = 3600  # evict finished tasks after 1 hour


def _gc_pass():
	"""Run one garbage-collection pass over the in-memory stores."""
	now = datetime.now(timezone.utc)
	stale_ids: list[str] = []
	for tid, t in tasks_store.items():
		finished_at = t.get("finishedAt")
		if finished_at:
			finished = datetime.fromisoformat(finished_at)
			if (now - finished).total_seconds() > TASK_TTL_SECONDS:
				stale_ids.append(tid)
	for tid in stale_ids:
		tasks_store.pop(tid, None)
		running_tasks.pop(tid, None)
		task_screenshots.pop(tid, None)
		task_network_data.pop(tid, None)
		task_console_data.pop(tid, None)
		# SP-09.6.12 / .13 — also evict cached metrics + cookies snapshots.
		task_performance.pop(tid, None)
		task_cookies.pop(tid, None)
		# SP-08.2.03 — also remove the persisted HAR file
		try:
			(HAR_DIR / f"{tid}.har").unlink(missing_ok=True)
		except Exception:
			pass
	# Remove orphaned sessions (no tasks reference them)
	active_session_ids = {t["sessionId"] for t in tasks_store.values()}
	stale_sessions = [sid for sid in sessions_store if sid not in active_session_ids]
	for sid in stale_sessions:
		sessions_store.pop(sid, None)
	if stale_ids or stale_sessions:
		logger.info(f"GC: evicted {len(stale_ids)} tasks, {len(stale_sessions)} sessions")


async def _gc_loop():
	"""Periodically evict stale tasks and sessions."""
	while True:
		await asyncio.sleep(60)
		try:
			_gc_pass()
		except Exception:
			logger.exception("GC loop error")


# ── Lifespan (startup + shutdown) ─────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
	gc_task = asyncio.create_task(_gc_loop())
	yield
	# Shutdown: cancel GC loop
	gc_task.cancel()
	# Cancel all running agent tasks
	for tid, task in list(running_tasks.items()):
		task.cancel()
	if running_tasks:
		await asyncio.gather(*running_tasks.values(), return_exceptions=True)
	running_tasks.clear()
	logger.info("Shutdown complete — all tasks cancelled")


# ── App ──────────────────────────────────────────────────────────────────────

# SP-08.2.02 — Rate limiter keyed on the API key when present, otherwise the
# client IP. 100 requests/min per key by default; configurable via env.
def _rate_limit_key(request: Request) -> str:
	api_key = request.headers.get("x-browser-use-api-key")
	return f"key:{api_key}" if api_key else f"ip:{get_remote_address(request)}"


_default_limit = os.getenv("BROWSER_USE_RATE_LIMIT", "100/minute")
limiter = Limiter(key_func=_rate_limit_key, default_limits=[_default_limit])

app = FastAPI(title="BrowserUse Local API", version="2.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(
	CORSMiddleware,
	allow_origins=["*"],
	allow_methods=["*"],
	allow_headers=["*"],
)

# ── In-memory stores ────────────────────────────────────────────────────────

tasks_store: dict[str, dict[str, Any]] = {}
sessions_store: dict[str, dict[str, Any]] = {}
running_tasks: dict[str, asyncio.Task] = {}
task_screenshots: dict[str, bytes] = {}  # task_id -> latest PNG screenshot bytes
task_network_data: dict[str, list[dict[str, Any]]] = {}  # task_id -> list of network entries
task_console_data: dict[str, list[dict[str, Any]]] = {}  # task_id -> list of console entries
# SP-09.6.12 / .13 — final-snapshot stores populated BEFORE the browser
# session is torn down, so the corresponding endpoints can keep returning
# real data after the agent task has finished.
task_performance: dict[str, dict[str, Any]] = {}
task_cookies: dict[str, list[dict[str, Any]]] = {}

# SP-09.6.11 — single shared lock for read-modify-write sequences across the
# in-memory stores. Single dict reads/writes are atomic in Python, but
# multi-step state transitions (e.g. GC) need this guard so they don't
# observe partial mutations from running task coroutines.
_stores_lock = asyncio.Lock()


# ── Models ──────────────────────────────────────────────────────────────────

class TaskStatus(str, Enum):
	started = "started"
	running = "running"
	finished = "finished"
	failed = "failed"
	stopped = "stopped"
	paused = "paused"


# SP-09.6.08 — default LLM model resolved from env at module load (fallback
# to gemini-2.5-pro since that's what the Qa app drives this image with).
_DEFAULT_LLM = os.getenv("DEFAULT_LLM_MODEL", "gemini-2.5-pro")


class CreateTaskRequest(BaseModel):
	# SP-09.6.09 / .10 — input validation and maxSteps cap.
	task: str = Field(..., min_length=1, max_length=10_000)
	llm: str | None = _DEFAULT_LLM
	startUrl: str | None = None
	maxSteps: int = Field(default=100, ge=1, le=500)
	sessionId: str | None = None
	metadata: dict | None = None
	secrets: dict | None = None
	allowedDomains: list[str] | None = None
	highlightElements: bool = False
	flashMode: bool = False
	thinking: bool = False
	vision: bool | str = "auto"
	structuredOutput: str | None = None
	systemPromptExtension: str | None = None
	# SP-09.6.01 — optional webhook URL fired with task result on completion.
	webhookUrl: str | None = None
	# SP-09.6.05 — opt-in CAPTCHA solver. When solveCaptchas is true and
	# captchaSolverUrl is set, the agent posts the CAPTCHA challenge to
	# that URL and uses the returned token. Defaults disable solving so
	# nothing happens unless the user explicitly opts in.
	solveCaptchas: bool = False
	captchaSolverUrl: str | None = None
	# SP-09.6.06 — let the agent enter cross-origin <iframe> contexts when
	# resolving selectors. Off by default for safety; turn on for sites
	# where the primary content lives inside an oauth/embed iframe.
	crossOriginIframes: bool = False

	@field_validator("startUrl", "webhookUrl", "captchaSolverUrl")
	@classmethod
	def _check_url(cls, v: str | None) -> str | None:
		if v is None or v == "":
			return v
		if not (v.startswith("http://") or v.startswith("https://")):
			raise ValueError("must be an http:// or https:// URL")
		return v


class UpdateTaskRequest(BaseModel):
	action: str  # stop, pause, resume


class CreateSessionRequest(BaseModel):
	profileId: str | None = None
	proxyCountryCode: str | None = None
	startUrl: str | None = None


class UpdateSessionRequest(BaseModel):
	action: str  # stop, pause, resume


# ── v1 models ───────────────────────────────────────────────────────────────

class V1RunTaskRequest(BaseModel):
	task: str
	llm_model: str | None = "gemini-2.5-flash"
	max_agent_steps: int = 100
	use_proxy: bool = False
	highlight_elements: bool = False
	use_adblock: bool = False
	browser_viewport_width: int = 1920
	browser_viewport_height: int = 1080
	start_url: str | None = None
	structured_output_json: str | None = None
	sensitive_data: dict[str, str] | None = None
	extend_system_message: str | None = None
	use_vision: bool | str = True
	max_actions_per_step: int = 5


# ── Custom discovery tools ──────────────────────────────────────────────────

def _create_discovery_tools():
	"""Create custom tools for discovery agents."""
	from browser_use import ActionResult, Tools
	from browser_use.tools.views import NoParamsAction

	tools = Tools()

	@tools.registry.action('Verify login was successful by checking for auth indicators like dashboard, logout button, user profile, or welcome message.', param_model=NoParamsAction)
	async def verify_login_success(params: NoParamsAction, browser_session) -> ActionResult:
		page = await browser_session.must_get_current_page()
		url = page.url
		title = await page.title()
		indicators = await page.evaluate("""() => {
			const body = document.body.innerText.toLowerCase();
			const hasLogout = !!document.querySelector('a[href*="logout"], button[class*="logout"], [data-testid*="logout"]');
			const hasDashboard = body.includes('dashboard') || body.includes('welcome');
			const hasProfile = !!document.querySelector('[class*="avatar"], [class*="profile"], [class*="user-menu"]');
			return { hasLogout, hasDashboard, hasProfile, bodySnippet: body.slice(0, 500) };
		}""")
		success = indicators.get('hasLogout') or indicators.get('hasDashboard') or indicators.get('hasProfile')
		return ActionResult(
			extracted_content=f"Login {'VERIFIED' if success else 'FAILED'}. URL: {url}, Title: {title}, Indicators: {indicators}",
		)

	@tools.registry.action('Analyze all forms on the current page and extract their structure, fields, validation rules, and purpose.', param_model=NoParamsAction)
	async def analyze_page_forms(params: NoParamsAction, browser_session) -> ActionResult:
		import json as _json
		page = await browser_session.must_get_current_page()
		forms_data = await page.evaluate("""() => {
			return Array.from(document.querySelectorAll('form')).map((form, i) => ({
				index: i,
				action: form.action,
				method: form.method,
				fields: Array.from(form.querySelectorAll('input, select, textarea')).map(el => ({
					tag: el.tagName.toLowerCase(),
					type: el.type || el.tagName.toLowerCase(),
					name: el.name,
					id: el.id,
					label: el.labels?.[0]?.textContent?.trim() || el.placeholder || el.name || '',
					required: el.required,
					pattern: el.pattern || null,
					minLength: el.minLength > 0 ? el.minLength : null,
					maxLength: el.maxLength > 0 ? el.maxLength : null,
					options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text) : null,
				})),
				buttons: Array.from(form.querySelectorAll('button, input[type="submit"]')).map(b => b.textContent?.trim() || b.value),
			}));
		}""")
		return ActionResult(
			extracted_content=f"Found {len(forms_data)} forms: {_json.dumps(forms_data, indent=2)}",
		)

	@tools.registry.action('Extract all navigation links and interactive elements from the current page for comprehensive site mapping.', param_model=NoParamsAction)
	async def extract_page_structure(params: NoParamsAction, browser_session) -> ActionResult:
		import json as _json
		page = await browser_session.must_get_current_page()
		structure = await page.evaluate("""() => {
			const links = Array.from(document.querySelectorAll('a[href]')).map(a => ({
				text: a.textContent?.trim().slice(0, 100),
				href: a.href,
				isInternal: a.href.startsWith(window.location.origin),
			})).filter(l => l.isInternal);
			const buttons = Array.from(document.querySelectorAll('button, [role="button"]')).map(b => ({
				text: b.textContent?.trim().slice(0, 100),
				type: b.type,
				disabled: b.disabled,
			}));
			const modals = document.querySelectorAll('[role="dialog"], .modal, [class*="modal"]').length;
			const dropdowns = document.querySelectorAll('select, [role="listbox"], [role="combobox"]').length;
			return { links, buttons, modals, dropdowns, url: window.location.href, title: document.title };
		}""")
		return ActionResult(
			extracted_content=_json.dumps(structure, indent=2),
		)

	@tools.registry.action('Wait for a Single Page Application to fully load by checking for loading indicators and content stability.', param_model=NoParamsAction)
	async def wait_for_spa_load(params: NoParamsAction, browser_session) -> ActionResult:
		import asyncio as _asyncio
		page = await browser_session.must_get_current_page()
		for _attempt in range(10):
			is_loading = await page.evaluate("""() => {
				const body = document.body.innerText.toLowerCase();
				const hasSpinner = !!document.querySelector('.spinner, .loading, [class*="loading"], [class*="skeleton"]');
				const hasLoadingText = body.includes('loading') && body.length < 200;
				return hasSpinner || hasLoadingText;
			}""")
			if not is_loading:
				content_length = await page.evaluate("() => document.body.innerText.length")
				return ActionResult(extracted_content=f"SPA loaded (content length: {content_length})")
			await _asyncio.sleep(1)
		return ActionResult(extracted_content="SPA may not have fully loaded after 10s", error="Timeout waiting for SPA")

	return tools


# ── HAR to network entries converter ───────────────────────────────────────

HAR_DIR = Path("/tmp/har")
HAR_DIR.mkdir(parents=True, exist_ok=True)


def _har_to_network_entries(har_path: Path) -> list[dict[str, Any]]:
	"""Read a HAR 1.2 file and convert entries to the task_network_data format."""
	if not har_path.exists():
		return []
	try:
		har = json.loads(har_path.read_bytes())
	except Exception:
		return []

	entries = []
	for e in har.get('log', {}).get('entries', []):
		req = e.get('request', {})
		resp = e.get('response', {})
		content = resp.get('content', {})
		url = req.get('url', '')

		# Determine resource type from mime/url
		mime = (content.get('mimeType') or '').lower().split(';')[0].strip()
		if any(mime.startswith(t) for t in ('application/json', 'application/xml', 'text/xml')):
			resource_type = 'fetch'
		elif 'javascript' in mime or 'css' in mime:
			resource_type = 'script'
		elif mime.startswith('text/html'):
			resource_type = 'document'
		elif mime.startswith(('image/', 'font/', 'audio/', 'video/')):
			resource_type = 'image'
		elif req.get('method', 'GET') in ('POST', 'PUT', 'PATCH', 'DELETE'):
			resource_type = 'fetch'
		else:
			resource_type = 'other'

		# Override: if URL looks like an API call, mark as fetch
		url_lower = url.lower()
		if any(p in url_lower for p in ('/api/', '/graphql', '/v1/', '/v2/', '/v3/', '/auth/', '/oauth', '/token', '/rest/')):
			resource_type = 'fetch'

		# Extract request body
		request_body = None
		post_data = req.get('postData')
		if post_data:
			request_body = post_data.get('text')

		# Extract response body
		response_body = None
		body_text = content.get('text')
		if body_text:
			if content.get('encoding') == 'base64':
				try:
					response_body = base64.b64decode(body_text).decode('utf-8', errors='replace')[:10000]
				except Exception:
					response_body = None
			else:
				response_body = body_text[:10000]

		# Build request/response header dicts
		req_headers = {h['name']: h['value'] for h in req.get('headers', []) if 'name' in h}
		resp_headers = {h['name']: h['value'] for h in resp.get('headers', []) if 'name' in h}

		entry = {
			'startedAt': e.get('startedDateTime', ''),
			'method': req.get('method', 'GET'),
			'url': url,
			'status': resp.get('status', 0),
			'statusText': resp.get('statusText', ''),
			'resourceType': resource_type,
			'duration': e.get('time', 0),
			'requestHeaders': req_headers,
			'responseHeaders': resp_headers,
			'requestBody': request_body,
			'responseBody': response_body,
			'size': content.get('size', 0),
		}
		entries.append(entry)

	return entries


# ── Agent runner ────────────────────────────────────────────────────────────

async def run_agent_task(
	task_id: str,
	task_desc: str,
	max_steps: int,
	start_url: str | None,
	llm_model: str = "gemini-2.5-flash",
	viewport_width: int = 1920,
	viewport_height: int = 1080,
	structured_output_json: str | None = None,
	sensitive_data: dict[str, str] | None = None,
	extend_system_message: str | None = None,
	use_vision: bool | str = True,
	max_actions_per_step: int = 5,
):
	"""Run a browser-use agent task in the background."""
	browser_session = None
	try:
		# Import inside try so any startup failure (permission errors, missing deps, etc.)
		# is captured and surfaced as task status=failed, instead of vanishing into asyncio
		# as "Task exception was never retrieved" and leaving the task stuck on `created` forever.
		from browser_use import Agent, BrowserSession, ChatGoogle

		api_key = os.getenv("GOOGLE_API_KEY")
		if not api_key:
			tasks_store[task_id]["status"] = TaskStatus.failed
			tasks_store[task_id]["output"] = "GOOGLE_API_KEY not set"
			tasks_store[task_id]["isSuccess"] = False
			tasks_store[task_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()
			task_screenshots.pop(task_id, None)
			return

		tasks_store[task_id]["status"] = TaskStatus.running

		llm = ChatGoogle(model=llm_model, api_key=api_key)
		executable_path = os.getenv("BROWSER_USE_EXECUTABLE_PATH")
		har_path = HAR_DIR / f"{task_id}.har"

		# Headless / extension config (SP-09.7) — default to headless + no default extensions
		# for reliable startup across environments (D-Bus / X11 quirks in containers can hang
		# headful Chromium for >30s, blowing the CDP connect timeout). Override via env when
		# you want the noVNC live-view back: BROWSER_USE_HEADLESS=false, BROWSER_USE_DEFAULT_EXTENSIONS=true.
		def _env_bool(name: str, default: bool) -> bool:
			val = os.getenv(name)
			if val is None:
				return default
			return val.strip().lower() in ("1", "true", "yes", "y", "on")

		_headless = _env_bool("BROWSER_USE_HEADLESS", True)
		_default_extensions = _env_bool("BROWSER_USE_DEFAULT_EXTENSIONS", False)

		browser_kwargs: dict[str, Any] = dict(
			headless=_headless,
			enable_default_extensions=_default_extensions,
			disable_security=True,
			viewport={"width": viewport_width, "height": viewport_height},
			record_har_path=str(har_path),
			record_har_content="embed",
			record_har_mode="full",
		)
		if executable_path:
			browser_kwargs["executable_path"] = executable_path
		browser_session = BrowserSession(**browser_kwargs)

		# Enable network + console capture
		network_entries: list[dict[str, Any]] = []
		console_entries: list[dict[str, Any]] = []
		task_network_data[task_id] = network_entries
		task_console_data[task_id] = console_entries

		async def _setup_network_capture(page):
			"""Attach network event listeners to the page."""
			async def _on_response(response):
				try:
					request = response.request
					resource_type = request.resource_type
					entry: dict[str, Any] = {
						'startedAt': datetime.now(timezone.utc).isoformat(),
						'method': request.method,
						'url': request.url,
						'status': response.status,
						'statusText': response.status_text,
						'resourceType': resource_type,
						'duration': 0,
						'requestHeaders': dict(request.headers) if request.headers else {},
						'responseHeaders': {},
						'requestBody': None,
						'responseBody': None,
						'size': 0,
					}
					if request.method in ('POST', 'PUT', 'PATCH'):
						try:
							entry['requestBody'] = request.post_data
						except Exception:
							pass
					if resource_type in ('fetch', 'xhr', 'document'):
						try:
							body = await response.text()
							entry['responseBody'] = body[:10000]
							entry['size'] = len(body)
						except Exception:
							pass
						try:
							entry['responseHeaders'] = dict(await response.all_headers())
						except Exception:
							pass
					network_entries.append(entry)
				except Exception:
					pass

			page.on('response', _on_response)

		async def _setup_console_capture(page):
			def _on_console(msg):
				try:
					import time
					console_entries.append({
						'level': msg.type,
						'text': msg.text,
						'url': msg.location.get('url', '') if msg.location else '',
						'lineNumber': msg.location.get('lineNumber', 0) if msg.location else 0,
						'timestamp': time.time(),
					})
				except Exception:
					pass
			page.on('console', _on_console)

		try:
			page = await browser_session.must_get_current_page()
			await _setup_network_capture(page)
			await _setup_console_capture(page)
		except Exception:
			pass  # Page may not be ready yet; network capture is best-effort

		if start_url:
			task_desc = f"First go to {start_url}. Then: {task_desc}"

		if structured_output_json:
			task_desc += (
				f"\n\nYou MUST return your final response as JSON matching this exact schema:\n"
				f"```json\n{structured_output_json}\n```"
			)

		step_urls: dict[int, str | None] = {}

		def _on_step(browser_state, agent_output, step_number):
			"""Cache the screenshot and URL after each agent step."""
			if browser_state.screenshot:
				try:
					task_screenshots[task_id] = base64.b64decode(browser_state.screenshot)
				except Exception:
					pass
			step_urls[step_number] = getattr(browser_state, 'url', None)

		tools = _create_discovery_tools()

		agent_kwargs = dict(
			llm=llm,
			task=task_desc,
			browser_session=browser_session,
			register_new_step_callback=_on_step,
			tool_calling_method='auto',
			max_actions_per_step=max_actions_per_step,
		)
		if sensitive_data:
			agent_kwargs['sensitive_data'] = sensitive_data
		if extend_system_message:
			agent_kwargs['extend_system_message'] = extend_system_message
		if use_vision is not True:
			agent_kwargs['use_vision'] = use_vision
		if tools:
			agent_kwargs['tools'] = tools

		agent = Agent(**agent_kwargs)

		import time, traceback
		_t0 = time.monotonic()
		try:
			result = await asyncio.wait_for(
				agent.run(max_steps=max_steps),
				timeout=1200,  # 20 minutes hard cap
			)
		except (asyncio.TimeoutError, TimeoutError) as _te:
			elapsed = time.monotonic() - _t0
			tb = traceback.format_exc()
			print(f"[smoke-debug] TimeoutError after {elapsed:.1f}s: {_te!r}\n{tb}", flush=True)
			tasks_store[task_id]["status"] = TaskStatus.failed
			tasks_store[task_id]["output"] = f"TimeoutError after {elapsed:.1f}s: {_te!r}"
			tasks_store[task_id]["isSuccess"] = False
			tasks_store[task_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()
			return

		# Extract final result
		final_result = result.final_result()
		is_success = result.is_successful() or False
		steps = []

		for i, step in enumerate(result.history):
			# Collect action names from model output
			action_names = []
			if step.model_output:
				for action in step.model_output.action:
					keys = list(action.model_dump(exclude_none=True).keys())
					if keys:
						action_names.append(keys[0])

			# Collect memory from action results
			memory = None
			for ar in step.result:
				if ar and ar.long_term_memory:
					memory = ar.long_term_memory

			# Collect element selectors from action results
			selectors = []
			for ar in step.result:
				if ar and ar.metadata and 'element_selector' in ar.metadata:
					selectors.append(ar.metadata['element_selector'])

			step_data = {
				"number": i + 1,
				"memory": memory,
				"url": step.state.url if step.state else step_urls.get(i + 1),
				"actions": action_names,
				"selectors": selectors,
			}
			steps.append(step_data)

		tasks_store[task_id]["status"] = TaskStatus.finished
		tasks_store[task_id]["output"] = final_result or "No output"
		tasks_store[task_id]["isSuccess"] = is_success
		tasks_store[task_id]["steps"] = steps
		tasks_store[task_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()

	except Exception as e:
		import traceback as _tb
		_full = _tb.format_exc()
		print(f"[smoke-debug] OUTER EXCEPTION: {e!r}\n{_full}", flush=True)
		tasks_store[task_id]["status"] = TaskStatus.failed
		tasks_store[task_id]["output"] = f"{type(e).__name__}: {e}"
		tasks_store[task_id]["isSuccess"] = False
		tasks_store[task_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()
	finally:
		task_screenshots.pop(task_id, None)
		# SP-09.6.12 / .13 — snapshot Web Vitals + cookies BEFORE stopping
		# the session, otherwise the corresponding endpoints return empty
		# after a task finishes.
		if browser_session:
			try:
				page = await browser_session.get_current_page()
				try:
					from browser_use.browser.watchdogs.performance_watchdog import PerformanceCollector
					collector = PerformanceCollector()
					metrics = await collector.collect(page)
					if metrics:
						task_performance[task_id] = metrics
				except Exception as e:
					logger.debug(f"[performance] capture failed for {task_id}: {e}")
				try:
					cookies = await page.context.cookies()
					if cookies:
						task_cookies[task_id] = list(cookies)
				except Exception as e:
					logger.debug(f"[cookies] capture failed for {task_id}: {e}")
			except Exception as e:
				logger.debug(f"[capture] could not get page for {task_id}: {e}")
			try:
				await browser_session.stop()  # triggers HAR write via watchdog
			except Exception:
				pass

		# Read HAR file written by watchdog and populate network data.
		# Keep the HAR file on disk (SP-08.2.03) so /api/v2/tasks/{id}/har
		# can serve it on demand. Files are removed by GC when the task is
		# evicted after TASK_TTL_SECONDS.
		try:
			har_file = HAR_DIR / f"{task_id}.har"
			har_entries = _har_to_network_entries(har_file)
			if har_entries:
				task_network_data[task_id] = har_entries
				logging.getLogger(__name__).info(f"[network] Loaded {len(har_entries)} entries from HAR for task {task_id}")
		except Exception as e:
			logging.getLogger(__name__).warning(f"[network] Failed to read HAR for task {task_id}: {e}")

		# SP-09.6.01 — fire optional webhook with task result.
		webhook_url = tasks_store.get(task_id, {}).get("webhookUrl")
		if webhook_url:
			asyncio.create_task(_deliver_webhook(task_id, webhook_url))


# ── Webhook delivery (SP-09.6.01) ──────────────────────────────────────────

async def _deliver_webhook(task_id: str, webhook_url: str) -> None:
	"""POST task result to webhook with 3-retry exponential backoff.

	Updates tasks_store[task_id]["webhookStatus"] to one of
	pending|delivered|failed. Never raises — webhook delivery is best-effort.
	"""
	import httpx
	task = tasks_store.get(task_id, {})
	payload = {
		"task_id": task_id,
		"status": task.get("status"),
		"output": task.get("output"),
		"finished_at": task.get("finishedAt"),
	}
	tasks_store.setdefault(task_id, {})["webhookStatus"] = "pending"
	delays = [1.0, 2.0, 4.0]
	async with httpx.AsyncClient(timeout=5.0) as cx:
		for attempt, delay in enumerate(delays, start=1):
			try:
				r = await cx.post(webhook_url, json=payload)
				if r.is_success:
					tasks_store[task_id]["webhookStatus"] = "delivered"
					logger.info(f"[webhook] delivered for task {task_id} (attempt {attempt})")
					return
				logger.warning(f"[webhook] non-2xx for task {task_id} (attempt {attempt}): {r.status_code}")
			except Exception as e:
				logger.warning(f"[webhook] attempt {attempt} for task {task_id} failed: {e}")
			if attempt < len(delays):
				await asyncio.sleep(delay)
	tasks_store[task_id]["webhookStatus"] = "failed"


# ── Auth helper ─────────────────────────────────────────────────────────────

def check_auth(api_key: str | None):
	"""SP-08.2.01 — validate API key against env config.

	Modes:
	  - BROWSER_USE_AUTH_DISABLED=true → bypass all checks (local dev escape hatch)
	  - BROWSER_USE_API_KEY set        → strict; reject mismatched/missing keys
	  - neither set                    → bypass (backwards-compatible default)

	The "neither set" default keeps local containers working out of the box;
	deployed/shared instances should set BROWSER_USE_API_KEY to enforce auth.
	"""
	if os.getenv("BROWSER_USE_AUTH_DISABLED", "").lower() in ("true", "1", "yes"):
		return
	expected = os.getenv("BROWSER_USE_API_KEY")
	if not expected:
		return
	if api_key != expected:
		raise HTTPException(status_code=401, detail="Invalid or missing API key")


# ── v2 Task endpoints ───────────────────────────────────────────────────────

@app.post("/api/v2/tasks", status_code=202)
async def create_task(
	body: CreateTaskRequest,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)

	task_id = str(uuid.uuid4())
	session_id = body.sessionId or str(uuid.uuid4())

	# Ensure session exists
	if session_id not in sessions_store:
		sessions_store[session_id] = {
			"id": session_id,
			"status": "active",
			"liveUrl": None,
			"startedAt": datetime.now(timezone.utc).isoformat(),
			"finishedAt": None,
		}

	now = datetime.now(timezone.utc).isoformat()
	tasks_store[task_id] = {
		"id": task_id,
		"sessionId": session_id,
		"llm": body.llm,
		"task": body.task,
		"status": TaskStatus.started,
		"startedAt": now,
		"finishedAt": None,
		"steps": [],
		"output": None,
		"outputFiles": [],
		"isSuccess": None,
		# SP-09.6.01 — optional webhook URL for completion delivery
		"webhookUrl": body.webhookUrl,
		# SP-09.6.05 — CAPTCHA solver opt-in (carried into agent settings
		# downstream when the watchdog supports it).
		"solveCaptchas": body.solveCaptchas,
		"captchaSolverUrl": body.captchaSolverUrl,
		# SP-09.6.06 — cross-origin iframe traversal flag
		"crossOriginIframes": body.crossOriginIframes,
	}

	# Launch agent in background
	bg_task = asyncio.create_task(
		run_agent_task(
			task_id,
			body.task,
			body.maxSteps,
			body.startUrl,
			llm_model=body.llm or "gemini-2.5-flash",
			structured_output_json=body.structuredOutput,
			sensitive_data=body.secrets,
			extend_system_message=body.systemPromptExtension,
			use_vision=body.vision,
		)
	)
	bg_task.add_done_callback(lambda t, tid=task_id: running_tasks.pop(tid, None))
	running_tasks[task_id] = bg_task

	return {"id": task_id, "sessionId": session_id}


@app.get("/api/v2/tasks/{task_id}")
async def get_task(
	task_id: str,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")
	return tasks_store[task_id]


@app.patch("/api/v2/tasks/{task_id}")
async def update_task(
	task_id: str,
	body: UpdateTaskRequest,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	if body.action == "stop" or body.action == "stop_task_and_session":
		if task_id in running_tasks:
			running_tasks[task_id].cancel()
		tasks_store[task_id]["status"] = TaskStatus.stopped
		tasks_store[task_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()

	return tasks_store[task_id]


@app.get("/api/v2/tasks")
async def list_tasks(
	pageSize: int = Query(10),
	pageNumber: int = Query(1),
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	items = list(tasks_store.values())
	start = (pageNumber - 1) * pageSize
	end = start + pageSize
	return {
		"items": items[start:end],
		"totalItems": len(items),
		"pageNumber": pageNumber,
		"pageSize": pageSize,
	}


STATIC_EXTENSIONS = {'.js', '.css', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.woff', '.woff2', '.ttf', '.eot', '.ico', '.map', '.webp'}


@app.get("/api/v2/tasks/{task_id}/har")
async def get_task_har(
	task_id: str,
	x_browser_use_api_key: str | None = Header(None),
):
	"""SP-08.2.03 — return the HAR file for a completed task as a download."""
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")
	har_path = HAR_DIR / f"{task_id}.har"
	if not har_path.exists():
		raise HTTPException(status_code=404, detail="HAR file not found")
	return FileResponse(
		path=str(har_path),
		media_type="application/json",
		filename=f"{task_id}.har",
	)


@app.get("/api/v2/tasks/{task_id}/network")
async def get_task_network(
	task_id: str,
	include_all: bool = Query(False),
	x_browser_use_api_key: str | None = Header(None),
):
	"""Return captured network requests for a task, filtered to API calls by default."""
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	all_entries = task_network_data.get(task_id, [])
	entries = all_entries

	if not include_all:
		filtered = []
		for e in all_entries:
			url_lower = e.get('url', '').lower()
			if e.get('resourceType') in ('fetch', 'xhr'):
				filtered.append(e)
			elif not any(url_lower.endswith(ext) for ext in STATIC_EXTENSIONS):
				if e.get('resourceType') == 'document':
					filtered.append(e)
		entries = filtered

	failed = [e for e in entries if e.get('status', 0) >= 400]
	slow = [e for e in entries if e.get('duration', 0) > 1000]

	return {
		"task_id": task_id,
		"entries": entries,
		"summary": {
			"totalRequests": len(all_entries),
			"apiRequests": len(entries),
			"failedRequests": len(failed),
			"slowRequests": len(slow),
			"totalDuration": sum(e.get('duration', 0) for e in entries),
		},
	}


# ── Console Logs endpoint ──────────────────────────────────────────────────

@app.get("/api/v2/tasks/{task_id}/console-logs")
async def get_task_console_logs(
	task_id: str,
	level: str = Query("all"),
	x_browser_use_api_key: str | None = Header(None),
):
	"""Return captured console log entries for a task."""
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	all_entries = task_console_data.get(task_id, [])
	entries = all_entries if level == "all" else [e for e in all_entries if e.get("level") == level]

	errors = sum(1 for e in all_entries if e.get("level") == "error")
	warnings = sum(1 for e in all_entries if e.get("level") in ("warning", "warn"))

	return {
		"task_id": task_id,
		"entries": entries,
		"summary": {
			"errors": errors,
			"warnings": warnings,
			"total": len(all_entries),
		},
	}


# ── Performance endpoint ──────────────────────────────────────────────────

@app.get("/api/v2/tasks/{task_id}/performance")
async def get_task_performance(
	task_id: str,
	x_browser_use_api_key: str | None = Header(None),
):
	"""Return Web Vitals performance metrics for a task.

	SP-09.6.12: prefers the snapshot taken at task-completion (stored in
	task_performance) and falls back to a live collect if the session is
	still around. Returns empty dict only when neither path yields data.
	"""
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	cached = task_performance.get(task_id)
	if cached:
		return {"task_id": task_id, "metrics": cached}

	# Fallback: try to collect from a still-live browser session
	try:
		task_data = tasks_store[task_id]
		session = task_data.get("_browser_session")
		if session:
			from browser_use.browser.watchdogs.performance_watchdog import PerformanceCollector
			collector = PerformanceCollector()
			page = await session.get_current_page()
			metrics = await collector.collect(page)
			return {"task_id": task_id, "metrics": metrics}
		return {"task_id": task_id, "metrics": {}}
	except Exception as e:
		return {"task_id": task_id, "metrics": {}, "error": str(e)}


# ── Cookies endpoint ──────────────────────────────────────────────────────

@app.get("/api/v2/tasks/{task_id}/cookies")
async def get_task_cookies(
	task_id: str,
	x_browser_use_api_key: str | None = Header(None),
):
	"""Return all cookies with full flags for the current browser context.

	SP-09.6.13: serves the snapshot taken at task-completion (task_cookies)
	when the session has been torn down; falls back to a live read while
	the session is still around.
	"""
	check_auth(x_browser_use_api_key)
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	cached = task_cookies.get(task_id)
	if cached:
		return {
			"task_id": task_id,
			"cookies": [
				{
					"name": c.get("name", ""),
					"value": c.get("value", ""),
					"domain": c.get("domain", ""),
					"path": c.get("path", "/"),
					"expires": c.get("expires", -1),
					"httpOnly": c.get("httpOnly", False),
					"secure": c.get("secure", False),
					"sameSite": c.get("sameSite", "None"),
				}
				for c in cached
			],
		}

	# Fallback: live read while session is still around.
	try:
		task_data = tasks_store[task_id]
		session = task_data.get("_browser_session")
		if session:
			page = await session.get_current_page()
			cookies = await page.context.cookies()
			return {
				"task_id": task_id,
				"cookies": [
					{
						"name": c.get("name", ""),
						"value": c.get("value", ""),
						"domain": c.get("domain", ""),
						"path": c.get("path", "/"),
						"expires": c.get("expires", -1),
						"httpOnly": c.get("httpOnly", False),
						"secure": c.get("secure", False),
						"sameSite": c.get("sameSite", "None"),
					}
					for c in cookies
				],
			}
		return {"task_id": task_id, "cookies": []}
	except Exception as e:
		return {"task_id": task_id, "cookies": [], "error": str(e)}


# ── HTTP Request Proxy ───────────────────────────────────────────────────

class HttpProxyRequest(BaseModel):
	url: str
	method: str = "GET"
	headers: dict[str, str] | None = None
	body: str | None = None
	timeout: int = 30

@app.post("/api/v2/http-request")
async def http_request_proxy(
	request: HttpProxyRequest,
	x_browser_use_api_key: str | None = Header(None),
):
	"""Make a direct HTTP request outside the browser context. For API testing, IDOR checks, header inspection."""
	check_auth(x_browser_use_api_key)

	import time as _time

	import httpx

	start = _time.time()
	try:
		async with httpx.AsyncClient(timeout=request.timeout, follow_redirects=True) as client:
			response = await client.request(
				method=request.method,
				url=request.url,
				headers=request.headers or {},
				content=request.body,
			)
			duration_ms = int((_time.time() - start) * 1000)

			# Truncate body to 10KB
			body_text = response.text[:10240] if response.text else ""

			return {
				"status": response.status_code,
				"headers": dict(response.headers),
				"body": body_text,
				"duration_ms": duration_ms,
				"url": str(response.url),
			}
	except Exception as e:
		return {"error": str(e), "duration_ms": int((_time.time() - start) * 1000)}


# ── v2 Session endpoints ────────────────────────────────────────────────────

@app.post("/api/v2/sessions", status_code=201)
async def create_session(
	body: CreateSessionRequest,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	session_id = str(uuid.uuid4())
	sessions_store[session_id] = {
		"id": session_id,
		"status": "active",
		"liveUrl": None,
		"startedAt": datetime.now(timezone.utc).isoformat(),
		"finishedAt": None,
	}
	return sessions_store[session_id]


@app.get("/api/v2/sessions/{session_id}")
async def get_session(
	session_id: str,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	if session_id not in sessions_store:
		raise HTTPException(status_code=404, detail="Session not found")
	return sessions_store[session_id]


@app.patch("/api/v2/sessions/{session_id}")
async def update_session(
	session_id: str,
	body: UpdateSessionRequest,
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	if session_id not in sessions_store:
		raise HTTPException(status_code=404, detail="Session not found")
	if body.action == "stop":
		sessions_store[session_id]["status"] = "stopped"
		sessions_store[session_id]["finishedAt"] = datetime.now(timezone.utc).isoformat()
	return sessions_store[session_id]


@app.get("/api/v2/sessions")
async def list_sessions(
	pageSize: int = Query(10),
	pageNumber: int = Query(1),
	x_browser_use_api_key: str | None = Header(None),
):
	check_auth(x_browser_use_api_key)
	items = list(sessions_store.values())
	start = (pageNumber - 1) * pageSize
	end = start + pageSize
	return {
		"items": items[start:end],
		"totalItems": len(items),
		"pageNumber": pageNumber,
		"pageSize": pageSize,
	}


# ── v2 Billing (stub) ───────────────────────────────────────────────────────

@app.get("/api/v2/billing/account")
async def get_billing(x_browser_use_api_key: str | None = Header(None)):
	check_auth(x_browser_use_api_key)
	return {
		"monthlyCreditsBalanceUsd": 999.0,
		"additionalCreditsBalanceUsd": 0.0,
		"totalCreditsBalanceUsd": 999.0,
		"rateLimit": 100,
		"planInfo": {"name": "self-hosted", "type": "unlimited"},
		"projectId": "local",
	}


# ── v1 Legacy endpoints ────────────────────────────────────────────────────

@app.post("/api/v1/run-task", status_code=202)
async def v1_run_task(
	body: V1RunTaskRequest,
	authorization: str | None = Header(None),
):
	task_id = str(uuid.uuid4())
	session_id = str(uuid.uuid4())

	sessions_store[session_id] = {
		"id": session_id,
		"status": "active",
		"liveUrl": None,
		"startedAt": datetime.now(timezone.utc).isoformat(),
		"finishedAt": None,
	}

	now = datetime.now(timezone.utc).isoformat()
	api_base = os.getenv("API_PUBLIC_URL", "http://localhost:8000")
	vnc_url = os.getenv("VNC_LIVE_URL", "http://localhost:6080/vnc_lite.html?autoconnect=true&resize=scale")
	tasks_store[task_id] = {
		"id": task_id,
		"sessionId": session_id,
		"llm": body.llm_model,
		"task": body.task,
		"status": TaskStatus.started,
		"startedAt": now,
		"finishedAt": None,
		"steps": [],
		"output": None,
		"outputFiles": [],
		"isSuccess": None,
		"live_url": vnc_url,
		"share_url": None,
	}

	bg_task = asyncio.create_task(
		run_agent_task(
			task_id,
			body.task,
			body.max_agent_steps,
			body.start_url,
			llm_model=body.llm_model or "gemini-2.5-flash",
			viewport_width=body.browser_viewport_width,
			viewport_height=body.browser_viewport_height,
			structured_output_json=body.structured_output_json,
			sensitive_data=body.sensitive_data,
			extend_system_message=body.extend_system_message,
			use_vision=body.use_vision,
			max_actions_per_step=body.max_actions_per_step,
		)
	)
	bg_task.add_done_callback(lambda t, tid=task_id: running_tasks.pop(tid, None))
	running_tasks[task_id] = bg_task

	return {"id": task_id}


@app.get("/api/v1/task/{task_id}")
async def v1_get_task(
	task_id: str,
	authorization: str | None = Header(None),
):
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")
	return tasks_store[task_id]


@app.get("/api/v1/task/{task_id}/status")
async def v1_get_task_status(
	task_id: str,
	authorization: str | None = Header(None),
):
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")
	return {"status": tasks_store[task_id]["status"]}


@app.get("/api/v1/task/{task_id}/screenshot")
async def v1_get_task_screenshot(task_id: str):
	"""Return the latest cached PNG screenshot for the given task."""
	if task_id not in tasks_store:
		raise HTTPException(status_code=404, detail="Task not found")

	png_bytes = task_screenshots.get(task_id)
	if not png_bytes:
		raise HTTPException(status_code=404, detail="No screenshot yet")

	return Response(content=png_bytes, media_type="image/png", headers={
		"Cache-Control": "no-cache, no-store, must-revalidate",
	})


@app.get("/api/v1/task/{task_id}/network")
async def v1_get_task_network(
	task_id: str,
	include_all: bool = Query(False),
	authorization: str | None = Header(None),
):
	"""v1 wrapper for network data."""
	return await get_task_network(task_id, include_all)


# ── Management ─────────────────────────────────────────────────────────────

@app.post("/api/v1/restart")
async def restart_browser():
	"""Restart all browser sessions to prevent zombie Chrome processes."""
	# Close all active sessions
	for task_id, task in list(running_tasks.items()):
		if not task.done():
			task.cancel()

	# Clear stores
	sessions_store.clear()
	task_screenshots.clear()
	task_network_data.clear()
	task_console_data.clear()

	return {'status': 'restarted', 'message': 'All sessions cleared. New tasks will start fresh.'}


# ── Health ──────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
	# SP-08.2.04 — return uppercase "OK" so the Dockerfile HEALTHCHECK
	# (`grep -q 'OK'`) matches. Existing JSON-shape consumers (Qa
	# checkBrowserUseHealth) only check HTTP status, so they're unaffected.
	return {"status": "OK", "mode": "self-hosted", "browser": "chromium"}


# ── Main ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
	import uvicorn

	port = int(os.getenv("API_PORT", "8000"))
	uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
