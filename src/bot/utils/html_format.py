"""HTML formatting utilities for Telegram messages.

Telegram's HTML mode only requires escaping 3 characters (<, >, &) vs the many
ambiguous Markdown v1 metacharacters, making it far more robust for rendering
Claude's output which contains underscores, asterisks, brackets, etc.
"""

import html
import re
from html.parser import HTMLParser
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse


HtmlAttr = Tuple[str, Optional[str]]

_ALLOWED_TELEGRAM_HTML_TAGS: Set[str] = {
    "a",
    "b",
    "blockquote",
    "code",
    "del",
    "em",
    "i",
    "ins",
    "pre",
    "s",
    "strike",
    "strong",
    "tg-spoiler",
    "u",
}
_ALLOWED_TELEGRAM_HTML_ATTRS: Dict[str, Set[str]] = {
    "a": {"href"},
    "code": {"class"},
}
_ALLOWED_TELEGRAM_URL_SCHEMES: Set[str] = {"http", "https", "tg"}
_CODE_LANGUAGE_CLASS_RE = re.compile(r"^language-[A-Za-z0-9_+.-]+$")


def escape_html(text: str) -> str:
    """Escape the 3 HTML-special characters for Telegram.

    This replaces all 3 _escape_markdown functions previously scattered
    across the codebase.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_html_attr(value: str) -> str:
    return escape_html(value).replace('"', "&quot;")


def _sanitize_href(value: str) -> Optional[str]:
    stripped = value.strip()
    if not stripped or any(ord(ch) < 32 for ch in stripped):
        return None

    parsed = urlparse(stripped)
    if parsed.scheme.lower() not in _ALLOWED_TELEGRAM_URL_SCHEMES:
        return None

    return _escape_html_attr(stripped)


def _sanitize_code_class(value: str) -> Optional[str]:
    stripped = value.strip()
    if not _CODE_LANGUAGE_CLASS_RE.fullmatch(stripped):
        return None
    return _escape_html_attr(stripped)


class _TelegramHtmlSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._parts: List[str] = []
        self._open_tags: List[str] = []

    def get_html(self) -> str:
        for tag in reversed(self._open_tags):
            self._parts.append(f"</{tag}>")
        self._open_tags.clear()
        return "".join(self._parts)

    def handle_data(self, data: str) -> None:
        self._parts.append(escape_html(data))

    def handle_entityref(self, name: str) -> None:
        self._parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._parts.append(f"&#{name};")

    def handle_starttag(self, tag: str, attrs: List[HtmlAttr]) -> None:
        tag_name = tag.lower()
        if tag_name not in _ALLOWED_TELEGRAM_HTML_TAGS:
            self._parts.append(self._escaped_start_tag(tag_name, attrs))
            return

        attr_text = self._allowed_attr_text(tag_name, attrs)
        self._parts.append(f"<{tag_name}{attr_text}>")
        self._open_tags.append(tag_name)

    def handle_endtag(self, tag: str) -> None:
        tag_name = tag.lower()
        if tag_name not in _ALLOWED_TELEGRAM_HTML_TAGS:
            self._parts.append(f"&lt;/{escape_html(tag_name)}&gt;")
            return

        if tag_name not in self._open_tags:
            return

        while self._open_tags:
            open_tag = self._open_tags.pop()
            self._parts.append(f"</{open_tag}>")
            if open_tag == tag_name:
                break

    def _allowed_attr_text(self, tag: str, attrs: List[HtmlAttr]) -> str:
        allowed_attrs = _ALLOWED_TELEGRAM_HTML_ATTRS.get(tag, set())
        parts: List[str] = []

        for attr_name, attr_value in attrs:
            attr = attr_name.lower()
            if attr not in allowed_attrs or attr_value is None:
                continue

            sanitized: Optional[str]
            if tag == "a" and attr == "href":
                sanitized = _sanitize_href(attr_value)
            elif tag == "code" and attr == "class":
                sanitized = _sanitize_code_class(attr_value)
            else:
                sanitized = None

            if sanitized is not None:
                parts.append(f' {attr}="{sanitized}"')

        return "".join(parts)

    def _escaped_start_tag(self, tag: str, attrs: List[HtmlAttr]) -> str:
        attr_parts: List[str] = []
        for attr_name, attr_value in attrs:
            attr = escape_html(attr_name.lower())
            if attr_value is None:
                attr_parts.append(f" {attr}")
            else:
                attr_parts.append(f' {attr}="{_escape_html_attr(attr_value)}"')
        return f"&lt;{escape_html(tag)}{''.join(attr_parts)}&gt;"


def _sanitize_telegram_html_fragment(text: str) -> str:
    sanitizer = _TelegramHtmlSanitizer()
    sanitizer.feed(text)
    sanitizer.close()
    return sanitizer.get_html()


def markdown_to_telegram_html(text: str) -> str:
    """Convert Claude's markdown output to Telegram-compatible HTML.

    Telegram supports a narrow HTML subset: <b>, <i>, <code>, <pre>,
    <a href>, <s>, <u>. This function converts common markdown patterns
    to that subset while preserving code blocks verbatim.

    Order of operations:
    1. Extract fenced code blocks -> placeholders
    2. Extract inline code -> placeholders
    3. Sanitize/preserve Telegram HTML allowlist in remaining text
    4. Convert bold (**text** / __text__)
    5. Convert italic (*text*, _text_ with word boundaries)
    6. Convert links [text](url)
    7. Convert headers (# Header -> <b>Header</b>)
    8. Convert strikethrough (~~text~~)
    9. Restore placeholders
    """
    placeholders: List[Tuple[str, str]] = []
    placeholder_counter = 0

    def _make_placeholder(html_content: str) -> str:
        nonlocal placeholder_counter
        key = f"\x00PH{placeholder_counter}\x00"
        placeholder_counter += 1
        placeholders.append((key, html_content))
        return key

    # --- 1. Extract fenced code blocks ---
    def _replace_fenced(m: re.Match) -> str:  # type: ignore[type-arg]
        lang = m.group(1) or ""
        code = m.group(2)
        escaped_code = escape_html(code)
        if lang:
            html_content = f'<pre><code class="language-{escape_html(lang)}">{escaped_code}</code></pre>'
        else:
            html_content = f"<pre><code>{escaped_code}</code></pre>"
        return _make_placeholder(html_content)

    text = re.sub(
        r"```(\w+)?\n(.*?)```",
        _replace_fenced,
        text,
        flags=re.DOTALL,
    )

    # --- 2. Extract inline code ---
    def _replace_inline_code(m: re.Match) -> str:  # type: ignore[type-arg]
        code = m.group(1)
        escaped_code = escape_html(code)
        return _make_placeholder(f"<code>{escaped_code}</code>")

    text = re.sub(r"`([^`\n]+)`", _replace_inline_code, text)

    # --- 3. Sanitize/preserve Telegram HTML allowlist in remaining text ---
    text = _sanitize_telegram_html_fragment(html.unescape(text))

    # --- 4. Bold: **text** or __text__ ---
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text)

    # --- 5. Italic: *text* (require non-space after/before) ---
    text = re.sub(r"\*(\S.*?\S|\S)\*", r"<i>\1</i>", text)
    # _text_ only at word boundaries (avoid my_var_name)
    text = re.sub(r"(?<!\w)_(\S.*?\S|\S)_(?!\w)", r"<i>\1</i>", text)

    # --- 6. Links: [text](url) ---
    def _replace_markdown_link(m: re.Match) -> str:  # type: ignore[type-arg]
        label: str = m.group(1)
        href = _sanitize_href(m.group(2))
        if href is None:
            return label
        return f'<a href="{href}">{label}</a>'

    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        _replace_markdown_link,
        text,
    )

    # --- 7. Headers: # Header -> <b>Header</b> ---
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)

    # --- 8. Strikethrough: ~~text~~ ---
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)

    # --- 9. Restore placeholders ---
    for key, html_content in placeholders:
        text = text.replace(key, html_content)

    return text
