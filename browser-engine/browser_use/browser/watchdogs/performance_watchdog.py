"""Performance watchdog — collects Web Vitals metrics via injected PerformanceObserver.

Metrics collected: LCP, INP (NOT FID — deprecated March 2024), CLS, FCP, TTFB, TBT.
"""

import json
import logging

logger = logging.getLogger(__name__)


class PerformanceCollector:
	"""Collects Web Vitals from a Playwright page via JavaScript injection.

	Usage:
		collector = PerformanceCollector()
		await collector.inject(page)
		# ... navigate and interact ...
		metrics = await collector.collect(page)
	"""

	# JavaScript to inject PerformanceObserver for Web Vitals
	INJECT_SCRIPT = """
	() => {
		window.__perfMetrics = { lcp: 0, cls: 0, fcp: 0, inp: 0, ttfb: 0, tbt: 0 };

		// LCP
		try {
			new PerformanceObserver((list) => {
				const entries = list.getEntries();
				if (entries.length > 0) {
					window.__perfMetrics.lcp = entries[entries.length - 1].startTime;
				}
			}).observe({ type: 'largest-contentful-paint', buffered: true });
		} catch(e) {}

		// CLS
		try {
			let clsValue = 0;
			new PerformanceObserver((list) => {
				for (const entry of list.getEntries()) {
					if (!entry.hadRecentInput) {
						clsValue += entry.value;
					}
				}
				window.__perfMetrics.cls = clsValue;
			}).observe({ type: 'layout-shift', buffered: true });
		} catch(e) {}

		// FCP
		try {
			new PerformanceObserver((list) => {
				const entries = list.getEntries();
				if (entries.length > 0) {
					window.__perfMetrics.fcp = entries[0].startTime;
				}
			}).observe({ type: 'paint', buffered: true });
		} catch(e) {}

		// INP (Interaction to Next Paint — replaces FID)
		try {
			new PerformanceObserver((list) => {
				for (const entry of list.getEntries()) {
					const duration = entry.duration || 0;
					if (duration > window.__perfMetrics.inp) {
						window.__perfMetrics.inp = duration;
					}
				}
			}).observe({ type: 'event', buffered: true, durationThreshold: 16 });
		} catch(e) {}

		// Long Tasks (for TBT calculation)
		try {
			let tbt = 0;
			new PerformanceObserver((list) => {
				for (const entry of list.getEntries()) {
					if (entry.duration > 50) {
						tbt += entry.duration - 50;
					}
				}
				window.__perfMetrics.tbt = tbt;
			}).observe({ type: 'longtask', buffered: true });
		} catch(e) {}

		// TTFB from Navigation Timing
		try {
			const nav = performance.getEntriesByType('navigation')[0];
			if (nav) {
				window.__perfMetrics.ttfb = nav.responseStart - nav.requestStart;
			}
		} catch(e) {}

		return 'Performance observers injected';
	}
	"""

	COLLECT_SCRIPT = """
	() => {
		const m = window.__perfMetrics || {};
		// Re-check TTFB in case page loaded after injection
		try {
			const nav = performance.getEntriesByType('navigation')[0];
			if (nav && nav.responseStart > 0) {
				m.ttfb = nav.responseStart - nav.requestStart;
			}
		} catch(e) {}

		// Page weight from resource timing
		try {
			const resources = performance.getEntriesByType('resource');
			m.pageWeight = resources.reduce((sum, r) => sum + (r.transferSize || 0), 0);
			m.requestCount = resources.length;
		} catch(e) {}

		return JSON.stringify(m);
	}
	"""

	async def inject(self, page) -> None:
		"""Inject PerformanceObserver scripts into the page."""
		try:
			await page.evaluate(self.INJECT_SCRIPT)
			logger.debug('[Performance] Observers injected')
		except Exception as e:
			logger.warning(f'[Performance] Failed to inject observers: {e}')

	async def collect(self, page) -> dict:
		"""Collect current Web Vitals metrics from the page."""
		try:
			result = await page.evaluate(self.COLLECT_SCRIPT)
			metrics = json.loads(result) if isinstance(result, str) else result
			logger.debug(f'[Performance] Collected metrics: {metrics}')
			return {
				'lcp': round(metrics.get('lcp', 0), 2),
				'inp': round(metrics.get('inp', 0), 2),
				'cls': round(metrics.get('cls', 0), 4),
				'fcp': round(metrics.get('fcp', 0), 2),
				'ttfb': round(metrics.get('ttfb', 0), 2),
				'tbt': round(metrics.get('tbt', 0), 2),
				'pageWeight': metrics.get('pageWeight', 0),
				'requestCount': metrics.get('requestCount', 0),
			}
		except Exception as e:
			logger.warning(f'[Performance] Failed to collect metrics: {e}')
			return {}
