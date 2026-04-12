"""Agent profile definitions and registry.

Loads agent roles, skills, tools, and permissions from
config/agent-profiles.yaml. Provides centralized lookup
for Boss agent to discover workers and their capabilities.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import structlog
import yaml

logger = structlog.get_logger()


@dataclass
class AgentProfile:
    """Profile for a single agent -- role, skills, tools, permissions."""

    agent_id: str
    role: str  # "coordinator" or "worker"
    description: str
    skills: List[str]
    tools: List[str]
    allowed_bots: List[str]
    max_concurrent_tasks: int
    timeout_seconds: int
    max_retries: int
    can_dispatch_to: List[str]
    can_receive_from: List[str]
    approved_directory: Optional[str] = None

    def has_skill(self, skill: str) -> bool:
        return skill in self.skills

    def can_dispatch(self, target_bot_id: str) -> bool:
        return target_bot_id in self.can_dispatch_to

    def get_agent_md_path(self) -> Optional[Path]:
        if self.approved_directory is None:
            return None
        return Path(self.approved_directory) / "AGENT.md"


class AgentRegistry:
    """Central registry of all agent profiles.

    Loaded once at startup. Not reloaded at runtime.
    """

    def __init__(self, profiles: Dict[str, AgentProfile]):
        self._profiles = profiles

    def get(self, agent_id: str) -> Optional[AgentProfile]:
        return self._profiles.get(agent_id)

    def get_all(self) -> Dict[str, AgentProfile]:
        return dict(self._profiles)

    def get_workers(self) -> Dict[str, AgentProfile]:
        return {k: v for k, v in self._profiles.items() if v.role == "worker"}

    def get_coordinators(self) -> Dict[str, AgentProfile]:
        return {k: v for k, v in self._profiles.items() if v.role == "coordinator"}

    def find_workers_by_skill(self, skill: str) -> List[str]:
        return [
            agent_id
            for agent_id, profile in self._profiles.items()
            if profile.role == "worker" and skill in profile.skills
        ]


def load_agent_profiles(config_path: Optional[Path] = None) -> AgentRegistry:
    """Load agent profiles from YAML config.

    Args:
        config_path: Path to agent-profiles.yaml. Defaults to
                     config/agent-profiles.yaml relative to project root.

    Returns:
        AgentRegistry with all loaded profiles.

    Raises:
        FileNotFoundError: If config file doesn't exist.
        ValueError: If config is invalid.
    """
    if config_path is None:
        config_path = Path("config") / "agent-profiles.yaml"

    if not config_path.exists():
        raise FileNotFoundError(f"Agent profiles config not found: {config_path}")

    with open(config_path, encoding="utf-8") as f:
        raw_data = yaml.safe_load(f)

    if not isinstance(raw_data, dict) or "agents" not in raw_data:
        raise ValueError("Agent profiles config must contain 'agents' key")

    profiles: Dict[str, AgentProfile] = {}
    for agent_id, agent_data in raw_data["agents"].items():
        profiles[agent_id] = AgentProfile(
            agent_id=agent_id,
            role=agent_data.get("role", "worker"),
            description=agent_data.get("description", ""),
            skills=agent_data.get("skills", []),
            tools=agent_data.get("tools", []),
            allowed_bots=agent_data.get("allowed_bots", []),
            max_concurrent_tasks=agent_data.get("max_concurrent_tasks", 3),
            timeout_seconds=agent_data.get("timeout_seconds", 3600),
            max_retries=agent_data.get("max_retries", 3),
            can_dispatch_to=agent_data.get("can_dispatch_to", []),
            can_receive_from=agent_data.get("can_receive_from", []),
            approved_directory=agent_data.get("approved_directory"),
        )

    registry = AgentRegistry(profiles)

    logger.info(
        "Agent profiles loaded",
        config_path=str(config_path),
        agent_count=len(profiles),
        agents=list(profiles.keys()),
        workers=list(registry.get_workers().keys()),
    )

    return registry
