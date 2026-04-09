"""Message chunking utilities for Telegram delivery.

Split large Claude responses into chunks respecting Telegram's 4096 char limit,
preserving code block boundaries and paragraph structure.
"""

import re
from typing import List

# Telegram message character limit
TELEGRAM_MAX_CHARS = 4096


def chunk_message_by_paragraphs(
    text: str, max_chars: int = TELEGRAM_MAX_CHARS
) -> List[str]:
    """Split text into chunks respecting Telegram's character limit.

    Priority: code blocks > paragraphs > sentences > hard split.
    Never splits mid-code-block (``` fence).

    Args:
        text: The full response text to split.
        max_chars: Maximum characters per chunk (default: 4096).

    Returns:
        List of text chunks, each <= max_chars.
    """
    if len(text) <= max_chars:
        return [text]

    chunks: List[str] = []
    current = ""

    # Split preserving code block boundaries
    segments = _split_by_code_blocks(text)

    for segment in segments:
        if len(segment) > max_chars:
            # Flush current buffer
            if current:
                chunks.append(current)
                current = ""
            # Split large segment by paragraphs/sentences
            chunks.extend(_split_large_segment(segment, max_chars))
        elif len(current) + len(segment) + 1 > max_chars:
            # Would overflow — flush current
            chunks.append(current)
            current = segment
        else:
            # Append with separator
            current = current + "\n" + segment if current else segment

    if current:
        chunks.append(current)

    # Final safety: hard-truncate any remaining oversized chunks
    return [_tail_truncate(c, max_chars) for c in chunks if c.strip()]


def _split_by_code_blocks(text: str) -> List[str]:
    """Split text into code block and non-code block segments."""
    segments: List[str] = []
    pattern = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
    parts = pattern.split(text)
    for part in parts:
        if part.strip():
            segments.append(part)
    return segments


def _split_large_segment(text: str, max_chars: int) -> List[str]:
    """Split a segment that exceeds max_chars by paragraphs, then sentences."""
    if len(text) <= max_chars:
        return [text]

    # Try splitting by double newlines (paragraphs)
    paragraphs = re.split(r"\n\n+", text)
    if any(len(p) > max_chars for p in paragraphs if p.strip()):
        # Some paragraphs still too big — split by sentences
        return _split_by_sentences(paragraphs, max_chars)

    result: List[str] = []
    current = ""
    for para in paragraphs:
        if not para.strip():
            continue
        if len(current) + len(para) + 2 > max_chars:
            if current:
                result.append(current)
            current = para
        else:
            current = current + "\n\n" + para if current else para
    if current:
        result.append(current)

    return result if result else [_tail_truncate(text, max_chars)]


def _split_by_sentences(paragraphs: List[str], max_chars: int) -> List[str]:
    """Split paragraphs by sentences when individual paragraphs exceed max."""
    result: List[str] = []
    current = ""

    for para in paragraphs:
        if not para.strip():
            continue
        if len(para) > max_chars:
            # Split by sentence boundaries (.!?)
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for sent in sentences:
                if len(current) + len(sent) + 1 > max_chars:
                    if current:
                        result.append(current)
                    current = sent
                else:
                    current = current + " " + sent if current else sent
        else:
            if len(current) + len(para) + 2 > max_chars:
                if current:
                    result.append(current)
                current = para
            else:
                current = current + "\n\n" + para if current else para

    if current:
        result.append(current)

    return result if result else [_tail_truncate("\n".join(paragraphs), max_chars)]


def _tail_truncate(text: str, max_chars: int) -> str:
    """Truncate text from the beginning, keeping the end."""
    if len(text) <= max_chars:
        return text
    return "\u2026" + text[-(max_chars - 1) :]
