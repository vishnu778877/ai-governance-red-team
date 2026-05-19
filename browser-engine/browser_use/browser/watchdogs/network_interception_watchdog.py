"""Network interception watchdog — enables fault injection for resilience testing.

Uses Playwright's page.route() to intercept and modify network requests.
Supports: timeout, error_500, error_503, slow, abort, pass-through.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class FaultRule:
	"""A rule for intercepting and faulting network requests."""
	pattern: str  # URL glob pattern (e.g., '**/api/**')
	fault_type: str  # timeout, error_500, error_503, slow, abort
	delay_ms: int = 30000  # For timeout/slow
	probability: float = 1.0  # 0-1, for intermittent faults
	active: bool = True


class NetworkInterceptionService:
	"""Manages network interception rules for a browser page.

	Usage:
		service = NetworkInterceptionService()
		await service.attach(page)
		service.add_rule(FaultRule(pattern='**/api/**', fault_type='error_500'))
		# ... run tests ...
		service.clear_rules()
		await service.detach(page)
	"""

	def __init__(self) -> None:
		self._rules: list[FaultRule] = []
		self._attached_pages: set = set()

	@property
	def rules(self) -> list[FaultRule]:
		return self._rules

	def add_rule(self, rule: FaultRule) -> None:
		"""Add a fault injection rule."""
		self._rules.append(rule)
		logger.info(f'[NetworkInterception] Added rule: {rule.pattern} -> {rule.fault_type}')

	def clear_rules(self) -> None:
		"""Remove all fault injection rules."""
		self._rules.clear()
		logger.info('[NetworkInterception] All rules cleared')

	def remove_rule(self, pattern: str) -> None:
		"""Remove rules matching a pattern."""
		self._rules = [r for r in self._rules if r.pattern != pattern]

	async def attach(self, page) -> None:
		"""Attach route interception to a Playwright page."""
		if id(page) in self._attached_pages:
			return

		async def _handle_route(route):
			url = route.request.url
			for rule in self._rules:
				if not rule.active:
					continue
				if not _url_matches(url, rule.pattern):
					continue

				# Probabilistic fault injection
				import random
				if rule.probability < 1.0 and random.random() > rule.probability:
					continue

				try:
					if rule.fault_type == 'timeout':
						await asyncio.sleep(rule.delay_ms / 1000)
						await route.abort('timedout')
						return
					elif rule.fault_type == 'error_500':
						await route.fulfill(status=500, body='Internal Server Error (injected)')
						return
					elif rule.fault_type == 'error_503':
						await route.fulfill(status=503, body='Service Unavailable (injected)')
						return
					elif rule.fault_type == 'slow':
						await asyncio.sleep(rule.delay_ms / 1000)
						await route.continue_()
						return
					elif rule.fault_type == 'abort':
						await route.abort('failed')
						return
				except Exception as e:
					logger.warning(f'[NetworkInterception] Fault injection failed: {e}')
					try:
						await route.continue_()
					except Exception:
						pass
					return

			# No matching rule — pass through
			await route.continue_()

		await page.route('**/*', _handle_route)
		self._attached_pages.add(id(page))
		logger.info('[NetworkInterception] Attached to page')

	async def detach(self, page) -> None:
		"""Remove route interception from a page."""
		try:
			await page.unroute('**/*')
			self._attached_pages.discard(id(page))
			logger.info('[NetworkInterception] Detached from page')
		except Exception as e:
			logger.warning(f'[NetworkInterception] Detach failed: {e}')


def _url_matches(url: str, pattern: str) -> bool:
	"""Simple glob-style URL matching."""
	# Convert glob to regex
	regex_pattern = pattern.replace('**', '§§§').replace('*', '[^/]*').replace('§§§', '.*')
	return bool(re.search(regex_pattern, url))
