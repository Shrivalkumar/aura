"""Builtin skills shipped as YAML definitions."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from app.core.errors import ValidationFailure
from app.observability.logging import get_logger
from app.skills.models import SkillDefinition, SkillRecord
from app.skills.store import SkillStore

log = get_logger(__name__)
BUILTIN_DIR = Path(__file__).parent


def load_builtin_skills(*, strict: bool = True, directory: Path | None = None) -> list[SkillDefinition]:
    """Parse every ``*.yaml`` in the builtin directory.

    ``strict=True`` raises ``ValidationFailure`` on the first invalid file; otherwise invalid
    files are logged and skipped.
    """
    out: list[SkillDefinition] = []
    for path in sorted((directory or BUILTIN_DIR).glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("top level must be a mapping")
            defn = SkillDefinition.model_validate(data)
            if defn.name != path.stem:
                raise ValueError(f"skill name '{defn.name}' must match file name '{path.stem}'")
        except (yaml.YAMLError, ValidationError, ValueError, OSError) as exc:
            if strict:
                raise ValidationFailure(f"invalid builtin skill {path.name}: {exc}") from exc
            log.warning("skill.builtin_invalid", file=path.name, error=str(exc)[:500])
            continue
        out.append(defn)
    return out


async def install_builtin_skills(store: SkillStore) -> list[SkillRecord]:
    """Upsert every builtin that parses as status "proposed", source "builtin" (unchanged ones are kept).

    Builtins become "validated" only after passing the real validation run (``validate_skill``).
    """
    return [await store.upsert_builtin(defn) for defn in load_builtin_skills(strict=False)]
