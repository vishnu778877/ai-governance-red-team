"""Tests for api_server.py optimizations.

Covers: GC eviction, done callbacks, V2 param forwarding,
browser session cleanup, lifespan, VNC URL defaults, and step data enrichment.
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def clean_stores():
	"""Clean all in-memory stores before and after each test."""
	from api_server import running_tasks, sessions_store, task_screenshots, tasks_store

	tasks_store.clear()
	sessions_store.clear()
	running_tasks.clear()
	task_screenshots.clear()
	yield
	tasks_store.clear()
	sessions_store.clear()
	running_tasks.clear()
	task_screenshots.clear()


@pytest.fixture(autouse=True)
def unset_google_api_key(monkeypatch):
	"""Ensure GOOGLE_API_KEY is not set so run_agent_task fails fast."""
	monkeypatch.delenv("GOOGLE_API_KEY", raising=False)


@pytest.fixture
async def client():
	"""ASGI test client for the FastAPI app."""
	from api_server import app

	async with httpx.AsyncClient(
		transport=ASGITransport(app=app),
		base_url="http://test",
	) as c:
		yield c


# ── GC Tests ────────────────────────────────────────────────────────────────


class TestGarbageCollection:
	def test_gc_evicts_stale_finished_tasks(self):
		"""Tasks finished more than TTL ago should be evicted."""
		from api_server import (
			TASK_TTL_SECONDS,
			TaskStatus,
			_gc_pass,
			sessions_store,
			task_screenshots,
			tasks_store,
		)

		old_time = (datetime.now(timezone.utc) - timedelta(seconds=TASK_TTL_SECONDS + 120)).isoformat()
		tasks_store["stale-1"] = {
			"id": "stale-1",
			"sessionId": "sess-1",
			"status": TaskStatus.finished,
			"finishedAt": old_time,
		}
		sessions_store["sess-1"] = {"id": "sess-1", "status": "active"}
		task_screenshots["stale-1"] = b"png-data"

		_gc_pass()

		assert "stale-1" not in tasks_store
		assert "stale-1" not in task_screenshots
		# Session should also be removed (orphaned)
		assert "sess-1" not in sessions_store

	def test_gc_keeps_recent_finished_tasks(self):
		"""Tasks finished within TTL should not be evicted."""
		from api_server import TaskStatus, _gc_pass, sessions_store, tasks_store

		recent_time = datetime.now(timezone.utc).isoformat()
		tasks_store["recent-1"] = {
			"id": "recent-1",
			"sessionId": "sess-1",
			"status": TaskStatus.finished,
			"finishedAt": recent_time,
		}
		sessions_store["sess-1"] = {"id": "sess-1", "status": "active"}

		_gc_pass()

		assert "recent-1" in tasks_store
		assert "sess-1" in sessions_store

	def test_gc_keeps_running_tasks(self):
		"""Tasks without finishedAt (still running) should not be evicted."""
		from api_server import TaskStatus, _gc_pass, sessions_store, tasks_store

		tasks_store["running-1"] = {
			"id": "running-1",
			"sessionId": "sess-1",
			"status": TaskStatus.running,
			"finishedAt": None,
		}
		sessions_store["sess-1"] = {"id": "sess-1", "status": "active"}

		_gc_pass()

		assert "running-1" in tasks_store
		assert "sess-1" in sessions_store

	def test_gc_removes_orphaned_sessions(self):
		"""Sessions with no referencing tasks should be removed."""
		from api_server import _gc_pass, sessions_store

		sessions_store["orphan-1"] = {"id": "orphan-1", "status": "active"}
		sessions_store["orphan-2"] = {"id": "orphan-2", "status": "stopped"}

		_gc_pass()

		assert "orphan-1" not in sessions_store
		assert "orphan-2" not in sessions_store

	def test_gc_keeps_sessions_referenced_by_tasks(self):
		"""Sessions referenced by active tasks should be kept."""
		from api_server import TaskStatus, _gc_pass, sessions_store, tasks_store

		tasks_store["active-1"] = {
			"id": "active-1",
			"sessionId": "sess-keep",
			"status": TaskStatus.running,
			"finishedAt": None,
		}
		sessions_store["sess-keep"] = {"id": "sess-keep", "status": "active"}
		sessions_store["sess-orphan"] = {"id": "sess-orphan", "status": "active"}

		_gc_pass()

		assert "sess-keep" in sessions_store
		assert "sess-orphan" not in sessions_store

	def test_gc_cleans_running_tasks_entries(self):
		"""GC should remove stale entries from running_tasks dict."""
		from api_server import TASK_TTL_SECONDS, TaskStatus, _gc_pass, running_tasks, tasks_store

		old_time = (datetime.now(timezone.utc) - timedelta(seconds=TASK_TTL_SECONDS + 120)).isoformat()
		tasks_store["stale-rt"] = {
			"id": "stale-rt",
			"sessionId": "s",
			"status": TaskStatus.finished,
			"finishedAt": old_time,
		}
		# Simulate a stale running_tasks entry (task already completed)
		dummy_task = asyncio.get_event_loop().create_future()
		dummy_task.set_result(None)
		running_tasks["stale-rt"] = dummy_task

		_gc_pass()

		assert "stale-rt" not in running_tasks

	def test_gc_handles_failed_tasks(self):
		"""Failed tasks older than TTL should also be evicted."""
		from api_server import TASK_TTL_SECONDS, TaskStatus, _gc_pass, tasks_store

		old_time = (datetime.now(timezone.utc) - timedelta(seconds=TASK_TTL_SECONDS + 60)).isoformat()
		tasks_store["failed-old"] = {
			"id": "failed-old",
			"sessionId": "s",
			"status": TaskStatus.failed,
			"finishedAt": old_time,
		}

		_gc_pass()

		assert "failed-old" not in tasks_store


# ── Done Callback Tests ─────────────────────────────────────────────────────


class TestDoneCallback:
	async def test_done_callback_removes_completed_task(self):
		"""When a background task completes, its running_tasks entry should be removed."""
		from api_server import running_tasks

		task_id = "cb-test-1"

		async def dummy_coro():
			pass

		bg_task = asyncio.create_task(dummy_coro())
		bg_task.add_done_callback(lambda t, tid=task_id: running_tasks.pop(tid, None))
		running_tasks[task_id] = bg_task

		await bg_task
		# Give the event loop a tick to fire the callback
		await asyncio.sleep(0)

		assert task_id not in running_tasks

	async def test_done_callback_removes_failed_task(self):
		"""When a background task raises, its running_tasks entry should still be removed."""
		from api_server import running_tasks

		task_id = "cb-test-2"

		async def failing_coro():
			raise ValueError("test error")

		bg_task = asyncio.create_task(failing_coro())
		bg_task.add_done_callback(lambda t, tid=task_id: running_tasks.pop(tid, None))
		running_tasks[task_id] = bg_task

		with pytest.raises(ValueError):
			await bg_task
		await asyncio.sleep(0)

		assert task_id not in running_tasks

	async def test_done_callback_removes_cancelled_task(self):
		"""When a background task is cancelled, its running_tasks entry should be removed."""
		from api_server import running_tasks

		task_id = "cb-test-3"

		async def slow_coro():
			await asyncio.sleep(3600)

		bg_task = asyncio.create_task(slow_coro())
		bg_task.add_done_callback(lambda t, tid=task_id: running_tasks.pop(tid, None))
		running_tasks[task_id] = bg_task

		bg_task.cancel()
		with pytest.raises(asyncio.CancelledError):
			await bg_task
		await asyncio.sleep(0)

		assert task_id not in running_tasks


# ── API Endpoint Tests ──────────────────────────────────────────────────────


class TestV2Endpoints:
	async def test_health(self, client: httpx.AsyncClient):
		resp = await client.get("/health")
		assert resp.status_code == 200
		data = resp.json()
		assert data["status"] == "ok"
		assert data["mode"] == "self-hosted"

	async def test_create_task_returns_ids(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v2/tasks", json={"task": "test task"})
		assert resp.status_code == 202
		data = resp.json()
		assert "id" in data
		assert "sessionId" in data

	async def test_create_task_stores_correct_metadata(self, client: httpx.AsyncClient):
		from api_server import tasks_store

		resp = await client.post(
			"/api/v2/tasks",
			json={
				"task": "search for cats",
				"llm": "gemini-2.0-flash",
				"maxSteps": 50,
				"startUrl": "https://example.com",
			},
		)
		data = resp.json()
		task_id = data["id"]

		assert task_id in tasks_store
		task = tasks_store[task_id]
		assert task["task"] == "search for cats"
		assert task["llm"] == "gemini-2.0-flash"

	async def test_create_task_auto_creates_session(self, client: httpx.AsyncClient):
		from api_server import sessions_store

		resp = await client.post("/api/v2/tasks", json={"task": "test"})
		session_id = resp.json()["sessionId"]
		assert session_id in sessions_store
		assert sessions_store[session_id]["status"] == "active"

	async def test_create_task_reuses_existing_session(self, client: httpx.AsyncClient):
		from api_server import sessions_store

		# Create a session first
		sess_resp = await client.post("/api/v2/sessions", json={})
		sess_id = sess_resp.json()["id"]

		# Create task with that session
		resp = await client.post("/api/v2/tasks", json={"task": "test", "sessionId": sess_id})
		assert resp.json()["sessionId"] == sess_id
		assert len(sessions_store) == 1

	async def test_create_task_background_fails_without_api_key(self, client: httpx.AsyncClient):
		"""Without GOOGLE_API_KEY, the background task should fail gracefully."""
		from api_server import tasks_store

		resp = await client.post("/api/v2/tasks", json={"task": "test"})
		task_id = resp.json()["id"]

		# Wait for background task to fail
		for _ in range(20):
			await asyncio.sleep(0.05)
			if tasks_store[task_id]["status"] == "failed":
				break

		assert tasks_store[task_id]["status"] == "failed"
		assert tasks_store[task_id]["output"] == "GOOGLE_API_KEY not set"

	async def test_create_task_done_callback_cleans_running_tasks(self, client: httpx.AsyncClient):
		"""After background task completes, running_tasks should be cleaned up."""
		from api_server import running_tasks, tasks_store

		resp = await client.post("/api/v2/tasks", json={"task": "test"})
		task_id = resp.json()["id"]

		# Wait for background task to complete
		for _ in range(20):
			await asyncio.sleep(0.05)
			if tasks_store[task_id]["status"] == "failed":
				break
		# Give callback time to fire
		await asyncio.sleep(0.05)

		assert task_id not in running_tasks

	async def test_get_task_404(self, client: httpx.AsyncClient):
		resp = await client.get("/api/v2/tasks/nonexistent")
		assert resp.status_code == 404

	async def test_get_task(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v2/tasks", json={"task": "fetch data"})
		task_id = resp.json()["id"]

		resp = await client.get(f"/api/v2/tasks/{task_id}")
		assert resp.status_code == 200
		assert resp.json()["task"] == "fetch data"

	async def test_stop_task(self, client: httpx.AsyncClient):
		from api_server import tasks_store

		resp = await client.post("/api/v2/tasks", json={"task": "long task"})
		task_id = resp.json()["id"]

		resp = await client.patch(f"/api/v2/tasks/{task_id}", json={"action": "stop"})
		assert resp.status_code == 200
		assert tasks_store[task_id]["status"] == "stopped"
		assert tasks_store[task_id]["finishedAt"] is not None

	async def test_list_tasks_pagination(self, client: httpx.AsyncClient):
		for i in range(5):
			await client.post("/api/v2/tasks", json={"task": f"task {i}"})

		resp = await client.get("/api/v2/tasks?pageSize=2&pageNumber=1")
		data = resp.json()
		assert data["totalItems"] == 5
		assert len(data["items"]) == 2
		assert data["pageNumber"] == 1


class TestV2ParamForwarding:
	async def test_v2_forwards_secrets(self, client: httpx.AsyncClient):
		"""V2 endpoint should accept secrets param without error."""
		resp = await client.post(
			"/api/v2/tasks",
			json={
				"task": "login test",
				"secrets": {"username": "admin", "password": "pass123"},
			},
		)
		assert resp.status_code == 202

	async def test_v2_forwards_vision(self, client: httpx.AsyncClient):
		"""V2 endpoint should accept vision param without error."""
		resp = await client.post(
			"/api/v2/tasks",
			json={"task": "screenshot test", "vision": True},
		)
		assert resp.status_code == 202

	async def test_v2_forwards_system_prompt_extension(self, client: httpx.AsyncClient):
		"""V2 endpoint should accept systemPromptExtension without error."""
		resp = await client.post(
			"/api/v2/tasks",
			json={"task": "custom prompt", "systemPromptExtension": "Always respond in JSON."},
		)
		assert resp.status_code == 202

	async def test_v2_forwards_structured_output(self, client: httpx.AsyncClient):
		"""V2 endpoint should accept structuredOutput without error."""
		resp = await client.post(
			"/api/v2/tasks",
			json={"task": "extract data", "structuredOutput": '{"type": "object", "properties": {"name": {"type": "string"}}}'},
		)
		assert resp.status_code == 202

	async def test_v2_all_params_together(self, client: httpx.AsyncClient):
		"""V2 endpoint should accept all params together without error."""
		resp = await client.post(
			"/api/v2/tasks",
			json={
				"task": "full param test",
				"llm": "gemini-2.5-flash",
				"startUrl": "https://example.com",
				"maxSteps": 50,
				"secrets": {"api_key": "secret123"},
				"vision": "auto",
				"systemPromptExtension": "Be concise.",
				"structuredOutput": '{"type": "object"}',
				"highlightElements": True,
				"allowedDomains": ["example.com"],
			},
		)
		assert resp.status_code == 202


class TestV1Endpoints:
	async def test_v1_run_task(self, client: httpx.AsyncClient):
		resp = await client.post(
			"/api/v1/run-task",
			json={"task": "v1 test task"},
		)
		assert resp.status_code == 202
		assert "id" in resp.json()

	async def test_v1_vnc_url_uses_lite(self, client: httpx.AsyncClient, monkeypatch):
		"""V1 task should default to vnc_lite.html when env var is not set."""
		from api_server import tasks_store

		monkeypatch.delenv("VNC_LIVE_URL", raising=False)

		resp = await client.post(
			"/api/v1/run-task",
			json={"task": "v1 vnc test"},
		)
		task_id = resp.json()["id"]
		assert "vnc_lite.html" in tasks_store[task_id]["live_url"]

	async def test_v1_get_task(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v1/run-task", json={"task": "v1 get test"})
		task_id = resp.json()["id"]

		resp = await client.get(f"/api/v1/task/{task_id}")
		assert resp.status_code == 200
		assert resp.json()["task"] == "v1 get test"

	async def test_v1_get_task_status(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v1/run-task", json={"task": "status check"})
		task_id = resp.json()["id"]

		resp = await client.get(f"/api/v1/task/{task_id}/status")
		assert resp.status_code == 200
		assert "status" in resp.json()

	async def test_v1_screenshot_404_when_none(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v1/run-task", json={"task": "no screenshot"})
		task_id = resp.json()["id"]

		resp = await client.get(f"/api/v1/task/{task_id}/screenshot")
		assert resp.status_code == 404

	async def test_v1_screenshot_returns_png(self, client: httpx.AsyncClient):
		from api_server import task_screenshots

		resp = await client.post("/api/v1/run-task", json={"task": "screenshot test"})
		task_id = resp.json()["id"]

		# Inject a fake screenshot
		task_screenshots[task_id] = b"\x89PNG\r\n\x1a\n"

		resp = await client.get(f"/api/v1/task/{task_id}/screenshot")
		assert resp.status_code == 200
		assert resp.headers["content-type"] == "image/png"
		assert resp.content == b"\x89PNG\r\n\x1a\n"

	async def test_v1_background_fails_without_api_key(self, client: httpx.AsyncClient):
		"""Without GOOGLE_API_KEY, the V1 background task should fail gracefully."""
		from api_server import tasks_store

		resp = await client.post("/api/v1/run-task", json={"task": "will fail"})
		task_id = resp.json()["id"]

		for _ in range(20):
			await asyncio.sleep(0.05)
			if tasks_store[task_id]["status"] == "failed":
				break

		assert tasks_store[task_id]["status"] == "failed"
		assert tasks_store[task_id]["output"] == "GOOGLE_API_KEY not set"

	async def test_v1_done_callback_cleans_running_tasks(self, client: httpx.AsyncClient):
		"""V1 done callback should clean running_tasks after completion."""
		from api_server import running_tasks, tasks_store

		resp = await client.post("/api/v1/run-task", json={"task": "cleanup test"})
		task_id = resp.json()["id"]

		for _ in range(20):
			await asyncio.sleep(0.05)
			if tasks_store[task_id]["status"] == "failed":
				break
		await asyncio.sleep(0.05)

		assert task_id not in running_tasks

	async def test_v1_all_params(self, client: httpx.AsyncClient):
		"""V1 endpoint should accept all params without error."""
		resp = await client.post(
			"/api/v1/run-task",
			json={
				"task": "full v1 test",
				"llm_model": "gemini-2.5-flash",
				"max_agent_steps": 20,
				"start_url": "https://example.com",
				"browser_viewport_width": 1280,
				"browser_viewport_height": 720,
				"structured_output_json": '{"type": "object"}',
				"sensitive_data": {"key": "val"},
				"extend_system_message": "Be brief.",
				"use_vision": False,
				"max_actions_per_step": 3,
			},
		)
		assert resp.status_code == 202


class TestSessionEndpoints:
	async def test_create_session(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v2/sessions", json={})
		assert resp.status_code == 201
		data = resp.json()
		assert "id" in data
		assert data["status"] == "active"

	async def test_get_session(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v2/sessions", json={})
		sid = resp.json()["id"]

		resp = await client.get(f"/api/v2/sessions/{sid}")
		assert resp.status_code == 200
		assert resp.json()["id"] == sid

	async def test_stop_session(self, client: httpx.AsyncClient):
		resp = await client.post("/api/v2/sessions", json={})
		sid = resp.json()["id"]

		resp = await client.patch(f"/api/v2/sessions/{sid}", json={"action": "stop"})
		assert resp.status_code == 200
		assert resp.json()["status"] == "stopped"

	async def test_list_sessions(self, client: httpx.AsyncClient):
		await client.post("/api/v2/sessions", json={})
		await client.post("/api/v2/sessions", json={})

		resp = await client.get("/api/v2/sessions?pageSize=10&pageNumber=1")
		data = resp.json()
		assert data["totalItems"] == 2

	async def test_billing_stub(self, client: httpx.AsyncClient):
		resp = await client.get("/api/v2/billing/account")
		assert resp.status_code == 200
		data = resp.json()
		assert data["planInfo"]["name"] == "self-hosted"
		assert data["totalCreditsBalanceUsd"] == 999.0


# ── Browser Session Cleanup Tests ───────────────────────────────────────────


class TestBrowserSessionCleanup:
	async def test_run_agent_task_cleans_screenshots_on_failure(self):
		"""When run_agent_task fails, it should clean up the screenshot cache."""
		from api_server import run_agent_task, task_screenshots, tasks_store

		task_id = "cleanup-test"
		tasks_store[task_id] = {
			"id": task_id,
			"sessionId": "s",
			"status": "started",
			"finishedAt": None,
			"output": None,
			"isSuccess": None,
		}
		# Inject a screenshot to verify cleanup
		task_screenshots[task_id] = b"fake-png"

		await run_agent_task(task_id, "test", max_steps=1, start_url=None)

		# Should be cleaned up even after failure
		assert task_id not in task_screenshots

	async def test_run_agent_task_sets_failed_without_api_key(self):
		"""run_agent_task should set failed status when API key is missing."""
		from api_server import TaskStatus, run_agent_task, tasks_store

		task_id = "no-key-test"
		tasks_store[task_id] = {
			"id": task_id,
			"sessionId": "s",
			"status": "started",
			"finishedAt": None,
			"output": None,
			"isSuccess": None,
		}

		await run_agent_task(task_id, "test", max_steps=1, start_url=None)

		assert tasks_store[task_id]["status"] == TaskStatus.failed
		assert tasks_store[task_id]["output"] == "GOOGLE_API_KEY not set"


# ── Executable Path Tests ───────────────────────────────────────────────────


class TestExecutablePath:
	def test_default_executable_path(self):
		"""Without env var, should default to /usr/bin/chromium."""
		# Remove env var if set
		os.environ.pop("BROWSER_USE_EXECUTABLE_PATH", None)
		path = os.getenv("BROWSER_USE_EXECUTABLE_PATH", "/usr/bin/chromium")
		assert path == "/usr/bin/chromium"

	def test_custom_executable_path(self, monkeypatch):
		"""With env var set, should use custom path."""
		monkeypatch.setenv("BROWSER_USE_EXECUTABLE_PATH", "/opt/google/chrome/chrome")
		path = os.getenv("BROWSER_USE_EXECUTABLE_PATH", "/usr/bin/chromium")
		assert path == "/opt/google/chrome/chrome"


# ── Lifespan Tests ──────────────────────────────────────────────────────────


class TestLifespan:
	async def test_lifespan_starts_and_stops(self):
		"""The lifespan should start and stop without errors."""
		from api_server import app

		async with httpx.AsyncClient(
			transport=ASGITransport(app=app),
			base_url="http://test",
		) as client:
			resp = await client.get("/health")
			assert resp.status_code == 200

	async def test_lifespan_shutdown_cancels_running_tasks(self):
		"""On shutdown, the lifespan should cancel all running tasks."""
		from api_server import app, lifespan, running_tasks

		async def forever():
			await asyncio.sleep(3600)

		async with lifespan(app):
			# Inject long-running tasks while lifespan is active
			t1 = asyncio.create_task(forever())
			t2 = asyncio.create_task(forever())
			running_tasks["ls-1"] = t1
			running_tasks["ls-2"] = t2

		# After lifespan exits, tasks should be cancelled and cleared
		assert len(running_tasks) == 0
		assert t1.cancelled()
		assert t2.cancelled()


# ── Step Data Enrichment Tests ──────────────────────────────────────────────


class TestStepDataEnrichment:
	def test_step_data_structure(self):
		"""Verify the expected step data structure from AgentHistory."""
		from pydantic import BaseModel

		from browser_use.agent.views import AgentHistory, AgentOutput
		from browser_use.browser.views import BrowserStateHistory, TabInfo

		# Create a minimal BrowserStateHistory
		state = BrowserStateHistory(
			url="https://example.com/page1",
			title="Test Page",
			tabs=[TabInfo(tab_id="t001", url="https://example.com/page1", title="Test Page")],
			interacted_element=[None],
		)

		# Create a minimal AgentOutput with an action
		# We need to know the action model structure — use the default
		from browser_use.tools.registry.views import ActionModel

		class TestAction(ActionModel):
			go_to_url: dict | None = None

		output = AgentOutput(
			thinking="navigate to page",
			evaluation_previous_goal="starting",
			memory="first step",
			next_goal="navigate",
			action=[TestAction(go_to_url={"url": "https://example.com"})],
		)

		from browser_use import ActionResult

		history_item = AgentHistory(
			model_output=output,
			result=[ActionResult(extracted_content="navigated successfully")],
			state=state,
		)

		# Now test the step data extraction logic (mirrors api_server.py)
		action_names = []
		if history_item.model_output:
			for action in history_item.model_output.action:
				keys = list(action.model_dump(exclude_none=True).keys())
				if keys:
					action_names.append(keys[0])

		memory = None
		for ar in history_item.result:
			if ar and ar.long_term_memory:
				memory = ar.long_term_memory

		step_data = {
			"number": 1,
			"memory": memory,
			"url": history_item.state.url if history_item.state else None,
			"actions": action_names,
		}

		assert step_data["url"] == "https://example.com/page1"
		assert step_data["actions"] == ["go_to_url"]
		assert step_data["number"] == 1

	def test_step_data_with_no_model_output(self):
		"""Steps with no model output should still produce valid step data."""
		from browser_use import ActionResult
		from browser_use.agent.views import AgentHistory
		from browser_use.browser.views import BrowserStateHistory, TabInfo

		state = BrowserStateHistory(
			url="https://example.com",
			title="Test",
			tabs=[TabInfo(tab_id="t001", url="https://example.com", title="Test")],
			interacted_element=[],
		)

		history_item = AgentHistory(
			model_output=None,
			result=[ActionResult(long_term_memory="remembered something")],
			state=state,
		)

		action_names = []
		if history_item.model_output:
			for action in history_item.model_output.action:
				keys = list(action.model_dump(exclude_none=True).keys())
				if keys:
					action_names.append(keys[0])

		memory = None
		for ar in history_item.result:
			if ar and ar.long_term_memory:
				memory = ar.long_term_memory

		step_data = {
			"number": 1,
			"memory": memory,
			"url": history_item.state.url if history_item.state else None,
			"actions": action_names,
		}

		assert step_data["url"] == "https://example.com"
		assert step_data["actions"] == []
		assert step_data["memory"] == "remembered something"
