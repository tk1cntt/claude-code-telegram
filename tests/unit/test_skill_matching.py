"""Unit tests for skill matching: keyword extraction, exact match, least-loaded, and select_worker chain."""

from typing import Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest


# ============================================================
# Task 1: Keyword extraction tests (SKILL_KEYWORD_MAP + extract_skills_from_description)
# ============================================================


class TestExtractSkillsFromDescription:
    """Tests for extract_skills_from_description() from src/config/skill_keywords.py"""

    def test_implement_api_endpoint_returns_code_generation(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("implement a new API endpoint")
        assert "code_generation" in result

    def test_debug_crash_returns_debugging(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("debug the crash in login")
        assert "debugging" in result

    def test_write_tests_refactor_returns_multi_match(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("write tests and refactor the code")
        assert "code_generation" in result
        assert "unit_testing" in result
        assert "refactoring" in result

    def test_hello_world_returns_empty(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("hello world")
        assert result == []

    def test_case_insensitive_matching(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("DEBUG the bug")
        assert "debugging" in result

    def test_skill_keyword_map_has_ten_skills(self):
        from src.config.skill_keywords import SKILL_KEYWORD_MAP

        assert isinstance(SKILL_KEYWORD_MAP, dict)
        assert len(SKILL_KEYWORD_MAP) == 10
        for skill, keywords in SKILL_KEYWORD_MAP.items():
            assert isinstance(skill, str)
            assert isinstance(keywords, list)
            assert all(isinstance(k, str) for k in keywords)

    def test_research_description_returns_web_research(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("research the best database pattern")
        assert "web_research" in result

    def test_documentation_description_returns_documentation(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("write documentation for the API")
        assert "documentation" in result

    def test_empty_description_returns_empty(self):
        from src.config.skill_keywords import extract_skills_from_description

        result = extract_skills_from_description("")
        assert result == []

    def test_deduplication_of_skills(self):
        from src.config.skill_keywords import extract_skills_from_description

        # "code" appears in code_generation keywords; mention it multiple times
        result = extract_skills_from_description(
            "code code code implement a feature"
        )
        # code_generation should appear only once
        assert result.count("code_generation") == 1

