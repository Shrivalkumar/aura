from pathlib import Path

import pytest

from app.core.errors import PathOutsideSandbox
from app.security.sandbox import PathGuard


def _layout(tmp_path: Path) -> tuple[Path, Path]:
    desktop = tmp_path / "Desktop"
    aura = desktop / "AURA"
    (aura / "backend" / "app").mkdir(parents=True)
    (aura / "backend" / "app" / "main.py").write_text("x")
    return desktop, aura


def test_allowed_parent_folder_cannot_reach_aura_itself(tmp_path):
    desktop, aura = _layout(tmp_path)
    g = PathGuard([desktop], protected=[aura])
    assert g.resolve(desktop / "shrival.txt") == (desktop / "shrival.txt").resolve()
    for bad in (aura, aura / "backend" / "app" / "main.py", desktop / "AURA" / "new.txt"):
        with pytest.raises(PathOutsideSandbox):
            g.resolve(bad)


def test_symlink_into_aura_is_refused(tmp_path):
    desktop, aura = _layout(tmp_path)
    (desktop / "sneaky").symlink_to(aura / "backend")
    g = PathGuard([desktop], protected=[aura])
    with pytest.raises(PathOutsideSandbox):
        g.resolve(desktop / "sneaky" / "app" / "main.py")


def test_workspace_inside_protected_dir_still_works(tmp_path):
    _, aura = _layout(tmp_path)
    ws = aura / "backend" / "data" / "workspace"
    g = PathGuard([ws], protected=[aura])
    assert g.resolve("notes.md") == (ws / "notes.md").resolve()
    with pytest.raises(PathOutsideSandbox):
        g.resolve(aura / "backend" / "app" / "main.py")


def test_multiple_roots_second_root_by_absolute_path(tmp_path):
    ws, desktop = tmp_path / "AURA-Workspace", tmp_path / "Desktop"
    g = PathGuard([ws, desktop])
    assert g.resolve("a.txt") == (ws / "a.txt").resolve()  # relative -> default (first) root
    assert g.resolve(desktop / "b.txt") == (desktop / "b.txt").resolve()


def test_planner_is_told_about_extra_allowed_folders(tmp_path):
    from types import SimpleNamespace

    from app.agent.runtime.loop import TaskRunner

    runner = TaskRunner.__new__(TaskRunner)
    runner.observer = SimpleNamespace(path_guard=PathGuard([tmp_path / "ws", tmp_path / "Desktop"]))
    note = runner._folders_note()
    assert str((tmp_path / "Desktop").resolve()) in note and "absolute" in note.lower()
