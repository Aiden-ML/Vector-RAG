"""Load progressive-disclosure Agno Skills from local Vector skill directories."""

from pathlib import Path
from typing import Any

from agno.skills import LocalSkills, Skills

from ..core.config import Settings

DEFAULT_SKILLS_DIR = Path(__file__).resolve().parents[3] / "skills"
BUILTIN_SKILLS_DIR = Path(__file__).resolve().parent / "builtin_skills"


def resolve_skills_dir(settings: Settings) -> Path | None:
    if settings.skills_path is not None:
        return settings.skills_path if settings.skills_path.is_dir() else None
    for candidate in (DEFAULT_SKILLS_DIR, BUILTIN_SKILLS_DIR):
        if candidate.is_dir() and any(candidate.glob("*/SKILL.md")):
            return candidate
    return None


def load_vector_skills(settings: Settings) -> Skills | None:
    """Build an Agno Skills registry if a valid skills directory exists."""
    skills_dir = resolve_skills_dir(settings)
    if skills_dir is None:
        return None
    registry = Skills(loaders=[LocalSkills(str(skills_dir))])
    return registry if registry.get_all_skills() else None


def list_vector_skills_metadata(settings: Settings) -> list[dict[str, Any]]:
    """Return public metadata for loaded Vector Skills."""
    registry = load_vector_skills(settings)
    if registry is None:
        return []
    return [
        {
            "name": skill.name,
            "description": skill.description,
            "scripts": list(getattr(skill, "scripts", []) or []),
            "references": list(getattr(skill, "references", []) or []),
        }
        for skill in registry.get_all_skills()
    ]


def load_skill_instructions(
    settings: Settings, skill_names: list[str]
) -> tuple[list[tuple[str, str]], list[str]]:
    """Load full SKILL.md instruction bodies for explicitly selected skill names."""
    if not skill_names:
        return [], []
    registry = load_vector_skills(settings)
    by_name = {skill.name: skill for skill in (registry.get_all_skills() if registry else [])}
    loaded: list[tuple[str, str]] = []
    missing: list[str] = []
    for name in skill_names:
        skill = by_name.get(name)
        if skill is None:
            missing.append(name)
            continue
        body = str(getattr(skill, "instructions", "") or "").strip()
        if not body:
            source_path = getattr(skill, "source_path", None)
            if source_path:
                skill_md = Path(source_path) / "SKILL.md"
                if skill_md.is_file():
                    body = skill_md.read_text(encoding="utf-8", errors="replace").strip()
        loaded.append((name, body or skill.description))
    return loaded, missing
