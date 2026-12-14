"""``validation.setup_files``: fixtures written through the executor before validation runs."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.database.session import Database
from app.skills.models import SkillValidation
from app.skills.runner import SkillRunner, validate_skill
from app.skills.store import SkillStore
from tests.unit.test_skills_runner import FakeExecutor, make_skill


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../escape.txt", "a/../../b", "a/..", "has space.txt", "x{{inputs.a}}"]
)
def test_setup_file_paths_must_be_plain_relative(path: str) -> None:
    with pytest.raises(ValidationError):
        SkillValidation(setup_files={path: "x"})


def test_setup_files_bounded() -> None:
    with pytest.raises(ValidationError):
        SkillValidation(setup_files={f"f{i}.txt": "" for i in range(21)})
    with pytest.raises(ValidationError):
        SkillValidation(setup_files={"big.txt": "x" * 100_001})
    ok = SkillValidation(setup_files={"proj/tests/test_a.py": "def test(): pass\n", "a..b.txt": ""})
    assert set(ok.setup_files) == {"proj/tests/test_a.py", "a..b.txt"}


async def test_validate_writes_fixtures_under_scratch_before_steps(db: Database) -> None:
    store = SkillStore(db)
    validation: dict[str, Any] = {
        "checks": [{"type": "file_exists", "path": "{{inputs.dir}}/note.md"}],
        "sample_inputs": {"dir": "d", "title": "t"},
        "setup_files": {"d/fixture.txt": "data"},
    }
    rec = await store.create(make_skill(validation=validation))
    ex = FakeExecutor()
    updated, report = await validate_skill(store, rec.id, SkillRunner(ex), scratch_dir="/ws/s")
    writes = [(t, a) for t, a in ex.calls if t == "fs_write"]
    fixture_path = writes[0][1]["path"]
    assert fixture_path.startswith("/ws/s/write_note_v1_") and fixture_path.endswith("/d/fixture.txt")
    assert ex.files[fixture_path] == "data"
    assert ex.calls[0][0] == "fs_create_dir"  # scratch dir, then fixtures, then skill steps
    assert report.success and updated.status == "validated"


async def test_fixture_write_failure_fails_validation(db: Database) -> None:
    store = SkillStore(db)
    validation: dict[str, Any] = {
        "checks": [{"type": "step_succeeded", "step": 0}],
        "sample_inputs": {"dir": "d", "title": "t"},
        "setup_files": {"d/fixture.txt": "data"},
    }
    rec = await store.create(make_skill(validation=validation))
    ex = FakeExecutor({"fs_write"})
    updated, report = await validate_skill(store, rec.id, SkillRunner(ex), scratch_dir="/ws/s")
    assert not report.success and "fixture" in (report.error or "")
    assert updated.status == "proposed"
    assert [t for t, _ in ex.calls] == ["fs_create_dir", "fs_write"]  # steps never ran


async def test_failed_revalidation_demotes_builtin_too(db: Database) -> None:
    store = SkillStore(db)
    rec = await store.create(make_skill(), status="validated", source="builtin")
    updated, _ = await validate_skill(store, rec.id, SkillRunner(FakeExecutor({"fs_write"})), scratch_dir="/ws/s")
    assert updated.status == "proposed"
