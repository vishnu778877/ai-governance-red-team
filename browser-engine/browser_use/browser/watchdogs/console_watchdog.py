"""Console watchdog — captures browser console messages via CDP Runtime domain."""

import logging
import time

from browser_use.browser.events import BrowserConnectedEvent
from browser_use.browser.watchdog_base import BaseWatchdog

logger = logging.getLogger(__name__)


class ConsoleWatchdog(BaseWatchdog):
	"""Captures console.log/warn/error messages from the browser."""

	LISTENS_TO = [BrowserConnectedEvent]
	EMITS = []

	def __init__(self) -> None:
		super().__init__()
		self._entries: list[dict] = []

	@property
	def entries(self) -> list[dict]:
		return self._entries

	def get_entries(self, level_filter: str = 'all') -> list[dict]:
		"""Get console entries, optionally filtered by level."""
		if level_filter == 'all':
			return self._entries
		return [e for e in self._entries if e['level'] == level_filter]

	def get_summary(self) -> dict:
		"""Get summary counts of console entries."""
		errors = sum(1 for e in self._entries if e['level'] == 'error')
		warnings = sum(1 for e in self._entries if e['level'] == 'warning')
		return {
			'errors': errors,
			'warnings': warnings,
			'total': len(self._entries),
		}

	def clear(self) -> None:
		"""Clear all captured entries."""
		self._entries.clear()

	async def on_BrowserConnectedEvent(self, event: BrowserConnectedEvent) -> None:
		"""When browser connects, listen for console messages via the page."""
		try:
			session = event.browser_session
			page = await session.get_current_page()
			if page:
				page.on('console', self._on_console_message)
				logger.debug('[ConsoleWatchdog] Attached console listener to page')
		except Exception as e:
			logger.warning(f'[ConsoleWatchdog] Failed to attach console listener: {e}')

	def _on_console_message(self, msg) -> None:  # type: ignore
		"""Handle a console message from the browser."""
		try:
			entry = {
				'level': msg.type if hasattr(msg, 'type') else 'log',
				'text': msg.text if hasattr(msg, 'text') else str(msg),
				'url': msg.location.get('url', '') if hasattr(msg, 'location') and msg.location else '',
				'lineNumber': msg.location.get('lineNumber', 0) if hasattr(msg, 'location') and msg.location else 0,
				'timestamp': time.time(),
			}
			self._entries.append(entry)

			if entry['level'] == 'error':
				logger.debug(f'[ConsoleWatchdog] Console error: {entry["text"][:200]}')
		except Exception:
			pass  # Non-blocking — never break the browser
