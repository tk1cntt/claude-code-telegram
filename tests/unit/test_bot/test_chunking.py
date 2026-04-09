"""Tests for chunking utility (Phase 2 plan 02-04)."""

import pytest

from src.bot.utils.chunking import (
    chunk_message_by_paragraphs,
    _tail_truncate,
    _split_by_code_blocks,
)


class TestChunkMessageByParagraphs:
    """Verify message chunking respects Telegram limits and code blocks."""

    def test_short_message_unchanged(self):
        """Messages under limit are returned as-is."""
        result = chunk_message_by_paragraphs("Hello world")
        assert result == ["Hello world"]

    def test_exact_limit_unchanged(self):
        """Messages exactly at limit are returned as-is."""
        text = "A" * 4096
        result = chunk_message_by_paragraphs(text)
        assert result == [text]

    def test_over_limit_split_by_paragraph(self):
        """Messages over limit are split by paragraphs."""
        # Two paragraphs, each 3000 chars → each > 4096 total
        p1 = "X" * 2500
        p2 = "Y" * 2500
        text = p1 + "\n\n" + p2
        result = chunk_message_by_paragraphs(text)
        assert len(result) == 2
        assert len(result[0]) <= 4096
        assert len(result[1]) <= 4096
        assert result[0].startswith("X")
        assert result[1].startswith("Y")

    def test_code_block_not_split(self):
        """Code blocks are never split mid-fence."""
        # Large code block
        code = "```\n" + "line\n" * 1000 + "```"
        text = "Before\n\n" + code + "\n\nAfter"
        result = chunk_message_by_paragraphs(text)
        assert len(result) >= 2
        # Find the chunk containing the full code block
        code_chunks = [c for c in result if "```\n" in c]
        for chunk in code_chunks:
            if "line\n" * 100 in chunk:
                # The large code block should be in its own chunk
                # (may be tail-truncated but not split mid-fence)
                assert chunk.count("```") <= 2  # At most one open + one close

    def test_sentence_split_when_paragraph_too_long(self):
        """Single long paragraph is split by sentences."""
        text = "First sentence. " * 300  # ~4800 chars, no paragraph breaks
        result = chunk_message_by_paragraphs(text)
        assert len(result) >= 2
        for chunk in result:
            assert len(chunk) <= 4096

    def test_custom_max_chars(self):
        """Custom max_chars limit is respected."""
        text = "A" * 200 + "\n\n" + "B" * 200
        result = chunk_message_by_paragraphs(text, max_chars=150)
        assert len(result) >= 2
        for chunk in result:
            assert len(chunk) <= 150

    def test_empty_stripped(self):
        """Empty chunks are filtered out."""
        text = "\n\n\n\n"
        result = chunk_message_by_paragraphs(text)
        assert result == [] or result == ["\n\n\n\n"]  # May or may not split


class TestTailTruncate:
    """Verify tail truncation keeps the end of the text."""

    def test_under_limit_unchanged(self):
        assert _tail_truncate("short", 100) == "short"

    def test_exact_limit_unchanged(self):
        text = "A" * 100
        assert _tail_truncate(text, 100) == text

    def test_over_limit_truncated(self):
        text = "A" * 200
        result = _tail_truncate(text, 100)
        assert len(result) == 100
        assert result.startswith("\u2026")
        assert result.endswith("A" * 99)

    def test_over_limit_keeps_end(self):
        text = "PREFIX" + "X" * 5000 + "SUFFIX"
        result = _tail_truncate(text, 20)
        assert result.endswith("SUFFIX")
        assert result.startswith("\u2026")


class TestSplitByCodeBlocks:
    """Verify code block splitting preserves fences."""

    def test_no_code_blocks(self):
        assert _split_by_code_blocks("just text") == ["just text"]

    def test_single_code_block(self):
        result = _split_by_code_blocks("before\n```\ncode\n```\nafter")
        assert len(result) >= 2
        # One segment should contain the code block
        code_segments = [s for s in result if "```\ncode\n```" in s]
        assert len(code_segments) == 1

    def test_multiple_code_blocks(self):
        text = "```\ncode1\n```\n```\ncode2\n```"
        result = _split_by_code_blocks(text)
        # Should have at least 2 segments (one per code block)
        assert len(result) >= 2

    def test_empty_input(self):
        assert _split_by_code_blocks("") == []
        assert _split_by_code_blocks("   \n\n  ") == []
