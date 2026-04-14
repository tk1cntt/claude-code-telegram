"""Skill keyword map for extracting skills from task descriptions.

Provides a static keyword map that maps each skill name to a list of
keywords. The ``extract_skills_from_description`` function uses this
map to determine which skills are relevant to a given task description.

Per D-03, the map is defined in code (not loaded from external config)
but structured so it can be extended without code changes.
"""

from typing import Dict, List

import structlog

logger = structlog.get_logger()

SKILL_KEYWORD_MAP: Dict[str, List[str]] = {
    "code_generation": ["code", "implement", "feature", "api", "endpoint", "function", "class"],
    "debugging": ["debug", "fix", "bug", "error", "issue", "crash"],
    "refactoring": ["refactor", "clean", "restructure", "optimize", "simplify"],
    "code_review": ["review", "audit", "inspect", "check quality"],
    "web_research": ["research", "search", "find", "investigate", "explore"],
    "architecture_review": ["analyze", "architecture", "design", "structure", "pattern"],
    "documentation": ["write", "document", "readme", "docs", "comment"],
    "unit_testing": ["test", "pytest", "coverage", "unittest", "assertion"],
    "integration_testing": ["integration", "e2e", "end-to-end", "smoke"],
    "bug_detection": ["detect bug", "find bug", "scan", "lint"],
}


def extract_skills_from_description(description: str) -> List[str]:
    """Extract skill names from a task description using keyword matching.

    Converts the description to lowercase and checks each skill's keyword
    list. For each keyword found as a substring in the description, adds
    the corresponding skill to results. Returns a deduplicated list of
    matched skills.

    Args:
        description: The task description text.

    Returns:
        A deduplicated list of matched skill names.
    """
    if not description:
        return []

    description_lower = description.lower()
    matched_skills: List[str] = []

    for skill, keywords in SKILL_KEYWORD_MAP.items():
        for keyword in keywords:
            if keyword.lower() in description_lower:
                if skill not in matched_skills:
                    matched_skills.append(skill)
                break  # One keyword match is enough for this skill

    logger.debug(
        "Skill extraction completed",
        description_length=len(description),
        matched_skills=matched_skills,
    )

    return matched_skills
