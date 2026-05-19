"""
Test SPA DOM readiness: smart polling waits for hydrated content instead of fixed sleep.

Tests verify that:
1. SPA pages with delayed hydration get their content captured
2. Static pages with immediate content are not slowed down
3. Permanently empty pages fall through after timeout (never block forever)

Usage:
	uv run pytest tests/ci/browser/test_spa_dom_readiness.py -v -s
"""

import asyncio

import pytest
from pytest_httpserver import HTTPServer

from browser_use.browser import BrowserSession
from browser_use.browser.profile import BrowserProfile


@pytest.fixture(scope='session')
def http_server():
	"""Create and provide a test HTTP server for SPA readiness tests."""
	server = HTTPServer()
	server.start()

	# Route 1: SPA-like page — empty root that hydrates after 500ms
	spa_html = """
	<!DOCTYPE html>
	<html>
	<head><title>SPA App</title></head>
	<body>
		<div id="root"></div>
		<script>
			setTimeout(function() {
				var root = document.getElementById('root');
				root.innerHTML = '<h1>Welcome</h1><button id="btn1">Click Me</button><a href="/about">About</a><input type="text" placeholder="Search...">';
			}, 500);
		</script>
	</body>
	</html>
	"""
	server.expect_request('/spa').respond_with_data(spa_html, content_type='text/html')

	# Route 2: Static page — immediate content, no JS hydration
	static_html = """
	<!DOCTYPE html>
	<html>
	<head><title>Static Page</title></head>
	<body>
		<h1>Hello World</h1>
		<button id="btn1">Click Me</button>
		<a href="/other">Link</a>
		<input type="text" placeholder="Name">
	</body>
	</html>
	"""
	server.expect_request('/static').respond_with_data(static_html, content_type='text/html')

	# Route 3: Permanently empty root — no JS, stays empty forever
	empty_html = """
	<!DOCTYPE html>
	<html>
	<head><title>Empty App</title></head>
	<body>
		<div id="root"></div>
	</body>
	</html>
	"""
	server.expect_request('/empty').respond_with_data(empty_html, content_type='text/html')

	yield server
	server.stop()


@pytest.fixture(scope='session')
def base_url(http_server):
	"""Return the base URL for the test HTTP server."""
	return f'http://{http_server.host}:{http_server.port}'


class TestSPADomReadiness:
	"""Test smart DOM readiness polling for SPA and static pages."""

	async def test_spa_delayed_hydration_gets_content(self, base_url):
		"""SPA that hydrates after 500ms should have content captured with sufficient wait time."""
		session = BrowserSession(
			browser_profile=BrowserProfile(
				headless=True,
				user_data_dir=None,
				keep_alive=True,
				wait_for_network_idle_page_load_time=1.0,  # enough for 500ms hydration
			)
		)
		await session.start()
		try:
			from browser_use.tools.service import Tools

			tools = Tools()
			await tools.navigate(url=f'{base_url}/spa', new_tab=False, browser_session=session)

			# Small sleep to let the page start loading
			await asyncio.sleep(0.1)

			state = await session.get_browser_state_summary(
				include_screenshot=False,
				include_recent_events=False,
			)

			assert state is not None, 'Browser state should not be None'
			assert state.dom_state is not None, 'DOM state should not be None'

			selector_map = state.dom_state.selector_map
			print(f'SPA selector_map keys: {list(selector_map.keys())}')
			for idx, node in selector_map.items():
				print(f'  [{idx}] {node.node_name} - {node.attributes}')

			# After hydration we should have at least 3 interactive elements (button, link, input)
			assert len(selector_map) >= 3, (
				f'Expected >= 3 interactive elements after SPA hydration, got {len(selector_map)}'
			)
		finally:
			await session.kill()

	async def test_static_page_not_slowed(self, base_url):
		"""Static page with immediate content should complete state retrieval quickly."""
		session = BrowserSession(
			browser_profile=BrowserProfile(
				headless=True,
				user_data_dir=None,
				keep_alive=True,
			)
		)
		await session.start()
		try:
			from browser_use.tools.service import Tools

			tools = Tools()
			await tools.navigate(url=f'{base_url}/static', new_tab=False, browser_session=session)

			state = await asyncio.wait_for(
				session.get_browser_state_summary(
					include_screenshot=False,
					include_recent_events=False,
				),
				timeout=3.0,
			)

			assert state is not None
			assert state.dom_state is not None

			selector_map = state.dom_state.selector_map
			print(f'Static selector_map keys: {list(selector_map.keys())}')
			for idx, node in selector_map.items():
				print(f'  [{idx}] {node.node_name} - {node.attributes}')

			# Static page should find elements
			assert len(selector_map) >= 2, (
				f'Expected >= 2 interactive elements on static page, got {len(selector_map)}'
			)
		finally:
			await session.kill()

	async def test_empty_root_falls_through(self, base_url):
		"""Permanently empty page should not block forever — falls through after timeout."""
		session = BrowserSession(
			browser_profile=BrowserProfile(
				headless=True,
				user_data_dir=None,
				keep_alive=True,
				wait_for_network_idle_page_load_time=0.5,
			)
		)
		await session.start()
		try:
			from browser_use.tools.service import Tools

			tools = Tools()
			await tools.navigate(url=f'{base_url}/empty', new_tab=False, browser_session=session)

			# Should complete within 5s even though page never hydrates
			state = await asyncio.wait_for(
				session.get_browser_state_summary(
					include_screenshot=False,
					include_recent_events=False,
				),
				timeout=5.0,
			)

			assert state is not None, 'Browser state should not be None even for empty page'
			assert state.dom_state is not None, 'DOM state should not be None even for empty page'
			print(f'Empty page selector_map: {list(state.dom_state.selector_map.keys())}')
		finally:
			await session.kill()
