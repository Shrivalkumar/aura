from __future__ import annotations

import pytest

from app.core.errors import NotFoundError
from app.database.session import Database
from app.skills.builtin import install_builtin_skills
from app.skills.matching import match_skill
from app.skills.store import SkillStore
from tests.unit.test_skills_runner import make_skill


async def test_versioning_and_crud(db: Database) -> None:
    store = SkillStore(db)
    v1 = await store.create(make_skill())
    v2 = await store.create(make_skill(description="Write a note file, improved"))
    assert (v1.version, v2.version) == (1, 2) and v2.definition.version == 2
    assert v1.status == "proposed"
    latest = await store.get_latest("write_note")
    assert latest is not None and latest.id == v2.id
    assert [r.version for r in await store.list(name="write_note")] == [2, 1]
    assert [r.id for r in await store.list(latest_only=True)] == [v2.id]
    rec = await store.record_result(v1.id, True)
    rec = await store.record_result(v1.id, False)
    assert (rec.success_count, rec.failure_count, rec.status) == (1, 1, "proposed")
    assert (await store.set_status(v1.id, "deprecated")).status == "deprecated"
    await store.delete(v1.id)
    with pytest.raises(NotFoundError):
        await store.get(v1.id)
    with pytest.raises(NotFoundError):
        await store.delete(v1.id)


async def test_install_builtins_is_idempotent(db: Database) -> None:
    store = SkillStore(db)
    first = await install_builtin_skills(store)
    assert {r.name for r in first} >= {
        "create_python_venv",
        "organize_folder_by_extension",
        "generate_markdown_report",
        "run_project_tests",
        "setup_cpp_project",
    }
    assert all(r.status == "proposed" and r.source == "builtin" for r in first)  # unvalidated until run
    second = await install_builtin_skills(store)
    assert [r.id for r in second] == [r.id for r in first]
    assert len(await store.list()) == len(first)


async def test_match_skill(db: Database) -> None:
    store = SkillStore(db)
    records = await install_builtin_skills(store)
    best = match_skill("set up a new C++ project with cmake", records)
    assert best[0][0].name == "setup_cpp_project"
    assert match_skill("create a python virtual environment", records)[0][0].name == "create_python_venv"
    assert match_skill("organize my downloads folder by file extension", records)[0][0].name == (
        "organize_folder_by_extension"
    )
    assert match_skill("run the tests", [r.definition for r in records])[0][0].name == "run_project_tests"
    assert match_skill("bake a chocolate cake", records) == []
