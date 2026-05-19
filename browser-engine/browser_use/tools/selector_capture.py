"""
Utility module to generate robust CSS/Playwright selectors from EnhancedDOMTreeNode objects.

Used to capture element selectors during BrowserUse test execution so they can
be used to generate Playwright scripts later.
"""

from __future__ import annotations

import logging
from typing import Any

from browser_use.dom.views import EnhancedDOMTreeNode

logger = logging.getLogger(__name__)

# Roles that Playwright's getByRole() recognizes
PLAYWRIGHT_ROLES = {
	'alert', 'alertdialog', 'application', 'article', 'banner', 'blockquote',
	'button', 'caption', 'cell', 'checkbox', 'code', 'columnheader', 'combobox',
	'complementary', 'contentinfo', 'definition', 'deletion', 'dialog', 'directory',
	'document', 'emphasis', 'feed', 'figure', 'form', 'generic', 'grid', 'gridcell',
	'group', 'heading', 'img', 'insertion', 'link', 'list', 'listbox', 'listitem',
	'log', 'main', 'marquee', 'math', 'meter', 'menu', 'menubar', 'menuitem',
	'menuitemcheckbox', 'menuitemradio', 'navigation', 'none', 'note', 'option',
	'paragraph', 'presentation', 'progressbar', 'radio', 'radiogroup', 'region',
	'row', 'rowgroup', 'rowheader', 'scrollbar', 'search', 'searchbox', 'separator',
	'slider', 'spinbutton', 'status', 'strong', 'subscript', 'superscript', 'switch',
	'tab', 'table', 'tablist', 'tabpanel', 'term', 'textbox', 'time', 'timer',
	'toolbar', 'tooltip', 'tree', 'treegrid', 'treeitem',
}

# Tags that typically contain clickable text
TEXT_BEARING_TAGS = {'button', 'a', 'span', 'label', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'td', 'th', 'li'}

# Input-like tags where getByLabel/getByPlaceholder are useful
INPUT_TAGS = {'input', 'textarea', 'select'}


def _escape_js_string(s: str) -> str:
	"""Escape a string for use inside a JS single-quoted string literal."""
	return s.replace('\\', '\\\\').replace("'", "\\'")


def _build_css_selector(node: EnhancedDOMTreeNode) -> str:
	"""Build a CSS selector from node attributes, preferring id then class."""
	attrs = node.attributes or {}
	tag = node.tag_name

	# data-testid is the strongest CSS selector
	for test_attr in ('data-testid', 'data-test-id', 'data-test', 'data-cy'):
		if test_attr in attrs and attrs[test_attr]:
			return f'[{test_attr}="{attrs[test_attr]}"]'

	# ID selector
	if 'id' in attrs and attrs['id']:
		return f'#{attrs["id"]}'

	# Name attribute (good for form elements)
	if 'name' in attrs and attrs['name'] and tag in INPUT_TAGS:
		return f'{tag}[name="{attrs["name"]}"]'

	# Type attribute for inputs (e.g., input[type="checkbox"])
	if 'type' in attrs and attrs['type'] and tag == 'input':
		return f'{tag}[type="{attrs["type"]}"]'

	# Class-based selector
	if 'class' in attrs and attrs['class']:
		classes = attrs['class'].strip().split()
		# Use first 2 non-dynamic classes
		meaningful = [c for c in classes if len(c) < 40 and not c.startswith('css-')][:2]
		if meaningful:
			class_selector = '.'.join(meaningful)
			return f'{tag}.{class_selector}'

	# Bare tag fallback
	return tag


def _build_playwright_locator(node: EnhancedDOMTreeNode) -> str:
	"""
	Build the best Playwright-native locator string for a node.

	Priority:
	1. data-testid / data-test-id -> page.getByTestId(...)
	2. Role + accessible name    -> page.getByRole(...)
	3. aria-label (inputs)       -> page.getByLabel(...)
	4. placeholder (inputs)      -> page.getByPlaceholder(...)
	5. Text content (buttons/links) -> page.getByText(...)
	6. CSS fallback              -> page.locator(...)
	"""
	attrs = node.attributes or {}
	tag = node.tag_name

	# 1. data-testid
	for test_attr in ('data-testid', 'data-test-id'):
		if test_attr in attrs and attrs[test_attr]:
			val = _escape_js_string(attrs[test_attr])
			return f"page.getByTestId('{val}')"

	# 2. Role + accessible name from AX tree
	ax_role = None
	ax_name = None
	if node.ax_node:
		ax_role = node.ax_node.role
		ax_name = node.ax_node.name

	if ax_role and ax_role in PLAYWRIGHT_ROLES:
		if ax_name:
			escaped_name = _escape_js_string(ax_name)
			return f"page.getByRole('{ax_role}', {{ name: '{escaped_name}' }})"
		else:
			# Role without accessible name — use getByRole with .first() to avoid
			# strict mode violations when multiple elements share the same role
			return f"page.getByRole('{ax_role}').first()"

	# 3. aria-label for inputs
	aria_label = attrs.get('aria-label', '')
	if aria_label and tag in INPUT_TAGS:
		val = _escape_js_string(aria_label)
		return f"page.getByLabel('{val}')"

	# 4. placeholder for inputs
	placeholder = attrs.get('placeholder', '')
	if placeholder and tag in INPUT_TAGS:
		val = _escape_js_string(placeholder)
		return f"page.getByPlaceholder('{val}')"

	# 5. Text content for buttons/links (from ax_node.name)
	if ax_name and tag in TEXT_BEARING_TAGS:
		val = _escape_js_string(ax_name)
		return f"page.getByText('{val}')"

	# 6. CSS fallback
	css = _build_css_selector(node)
	return f"page.locator('{_escape_js_string(css)}')"


def capture_element_selector(
	node: EnhancedDOMTreeNode,
	action: str,
	value: str | None = None,
) -> dict[str, Any]:
	"""
	Capture element selector information from an EnhancedDOMTreeNode.

	Args:
		node: The DOM tree node being interacted with.
		action: The action type (e.g., 'click', 'fill').
		value: Optional value for fill/input actions.

	Returns:
		A dict with playwright locator, css selector, xpath, tag, action, and value.
	"""
	try:
		playwright = _build_playwright_locator(node)
		css = _build_css_selector(node)
		xpath = node.xpath
		tag = node.tag_name

		return {
			'playwright': playwright,
			'css': css,
			'xpath': xpath,
			'tag': tag,
			'action': action,
			'value': value,
		}
	except Exception as e:
		logger.debug(f'Failed to capture element selector: {e}')
		return {
			'playwright': None,
			'css': None,
			'xpath': node.xpath if node else None,
			'tag': node.tag_name if node else None,
			'action': action,
			'value': value,
		}
