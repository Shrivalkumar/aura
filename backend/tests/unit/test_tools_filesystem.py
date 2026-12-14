from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from app.core.errors import ConflictError, NotFoundError, ToolError, ToolInputInvalid
from app.security.permissions import Permission
from app.tools.base import Tool, ToolContext
from app.tools.filesystem import TRASH_DIR_NAME, build_filesystem_tools

TOOLS = {t.spec.name: t for t in build_filesystem_tools()}


async def call(name: str, ctx: ToolContext, **kwargs: Any) -> tuple[Tool, Any, Any]:
    tool = TOOLS[name]
    args = tool.Input.model_validate(kwargs)
    out = await tool.run(args, ctx)
    return tool, args, out


def test_factory_and_specs() -> None:
    assert set(TOOLS) == {
        "fs_list",
        "fs_read",
        "fs_stat",
        "fs_search",
        "fs_write",
        "fs_create_dir",
        "fs_move",
        "fs_rename",
        "fs_delete",
    }
    for t in TOOLS.values():
        assert t.spec.category == "filesystem"
        assert t.spec.description
        t.describe()  # schemas serialize
    assert TOOLS["fs_read"].spec.permissions == {Permission.READ}
    assert TOOLS["fs_write"].spec.permissions == {Permission.WRITE}
    assert TOOLS["fs_delete"].spec.permissions == {Permission.SENSITIVE}
    assert TOOLS["fs_delete"].spec.reversible is False


async def test_write_read_roundtrip_and_verify(tool_ctx: ToolContext, workspace: Path) -> None:
    tool, args, out = await call("fs_write", tool_ctx, path="a/b/hello.txt", content="line1\nline2\nline3\n")
    assert (workspace / "a/b/hello.txt").read_text() == "line1\nline2\nline3\n"
    assert out.created is True
    assert out.sha256 == hashlib.sha256(b"line1\nline2\nline3\n").hexdigest()
    v = await tool.verify(args, out, tool_ctx)
    assert v.status == "passed"

    _, _, r = await call("fs_read", tool_ctx, path="a/b/hello.txt")
    assert "line2" in r.content and r.content.startswith("<untrusted_content")
    assert 'source="a/b/hello.txt"' in r.content
    assert r.lines_returned == 3

    _, _, r2 = await call("fs_read", tool_ctx, path="a/b/hello.txt", start_line=2, end_line=2)
    assert "line2" in r2.content and "line1" not in r2.content and "line3" not in r2.content


async def test_write_verify_detects_tampering(tool_ctx: ToolContext, workspace: Path) -> None:
    tool, args, out = await call("fs_write", tool_ctx, path="x.txt", content="original")
    (workspace / "x.txt").write_text("tampered")
    v = await tool.verify(args, out, tool_ctx)
    assert v.status == "failed"


async def test_write_modes(tool_ctx: ToolContext, workspace: Path) -> None:
    await call("fs_write", tool_ctx, path="m.txt", content="a")
    tool, args, out = await call("fs_write", tool_ctx, path="m.txt", content="b", mode="append")
    assert (workspace / "m.txt").read_text() == "ab"
    assert (await tool.verify(args, out, tool_ctx)).status == "passed"
    with pytest.raises(ConflictError):
        await call("fs_write", tool_ctx, path="m.txt", content="c", mode="create_only")
    await call("fs_write", tool_ctx, path="m.txt", content="z", mode="overwrite")
    assert (workspace / "m.txt").read_text() == "z"
    with pytest.raises(NotFoundError):
        await call("fs_write", tool_ctx, path="nope/f.txt", content="z", create_parents=False)


async def test_read_refuses_binary_and_truncates(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "bin.dat").write_bytes(b"\x00\x01\x02abc")
    with pytest.raises(ToolError):
        await call("fs_read", tool_ctx, path="bin.dat")
    (workspace / "big.txt").write_text("x" * 5000)
    _, _, r = await call("fs_read", tool_ctx, path="big.txt", max_bytes=100)
    assert r.truncated is True


async def test_list_and_stat(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "d1/d2").mkdir(parents=True)
    (workspace / "d1/f1.txt").write_text("1")
    (workspace / "d1/d2/f2.txt").write_text("22")
    (workspace / ".hidden").write_text("h")
    _, _, out = await call("fs_list", tool_ctx, path=".")
    assert [e.path for e in out.entries] == ["d1"]
    _, _, out = await call("fs_list", tool_ctx, path=".", recursive=True)
    paths = {e.path for e in out.entries}
    assert {"d1", "d1/d2", "d1/f1.txt", "d1/d2/f2.txt"} <= paths
    _, _, out = await call("fs_list", tool_ctx, path=".", recursive=True, max_entries=2)
    assert out.truncated and len(out.entries) == 2

    _, _, st = await call("fs_stat", tool_ctx, path="d1/d2/f2.txt")
    assert st.exists and st.type == "file" and st.size == 2
    assert st.sha256 == hashlib.sha256(b"22").hexdigest()
    _, _, st = await call("fs_stat", tool_ctx, path="missing.txt")
    assert st.exists is False


async def test_search(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "src").mkdir()
    (workspace / "src/a.py").write_text("def foo():\n    return 1\n# TODO fix\n")
    (workspace / "src/b.txt").write_text("TODO in txt\n")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules/x.py").write_text("TODO skip me\n")
    _, _, out = await call("fs_search", tool_ctx, pattern="TODO", glob="*.py")
    assert [(m.path, m.line_number) for m in out.matches] == [("src/a.py", 3)]
    assert "TODO fix" in out.content and out.content.startswith("<untrusted_content")
    _, _, out = await call("fs_search", tool_ctx, pattern=r"def \w+\(", regex=True)
    assert len(out.matches) == 1
    _, _, out = await call("fs_search", tool_ctx, pattern="todo", case_sensitive=False)
    assert len(out.matches) == 2
    _, _, out = await call("fs_search", tool_ctx, pattern="TODO", max_results=1)
    assert out.truncated and len(out.matches) == 1
    with pytest.raises(ToolInputInvalid):
        await call("fs_search", tool_ctx, pattern="(", regex=True)


async def test_create_dir_verify(tool_ctx: ToolContext, workspace: Path) -> None:
    tool, args, out = await call("fs_create_dir", tool_ctx, path="new/nested")
    assert (workspace / "new/nested").is_dir()
    assert (await tool.verify(args, out, tool_ctx)).status == "passed"


async def test_move_and_rename(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "a.txt").write_text("A")
    (workspace / "b.txt").write_text("B")
    tool, args, out = await call("fs_move", tool_ctx, source="a.txt", destination="sub/a2.txt")
    assert (workspace / "sub/a2.txt").read_text() == "A" and not (workspace / "a.txt").exists()
    assert (await tool.verify(args, out, tool_ctx)).status == "passed"

    with pytest.raises(ConflictError):
        await call("fs_move", tool_ctx, source="sub/a2.txt", destination="b.txt")
    tool, args, out = await call("fs_move", tool_ctx, source="sub/a2.txt", destination="b.txt", overwrite=True)
    assert (workspace / "b.txt").read_text() == "A"
    assert out.replaced_moved_to_trash and (workspace / out.replaced_moved_to_trash).read_text() == "B"

    tool, args, out = await call("fs_rename", tool_ctx, path="b.txt", new_name="c.txt")
    assert (workspace / "c.txt").exists() and not (workspace / "b.txt").exists()
    assert (await tool.verify(args, out, tool_ctx)).status == "passed"
    with pytest.raises(ToolInputInvalid):
        await call("fs_rename", tool_ctx, path="c.txt", new_name="x/y.txt")


def test_overwrite_escalates_to_sensitive(tool_ctx: ToolContext) -> None:
    for name, base in (("fs_move", {"source": "a", "destination": "b"}), ("fs_rename", {"path": "a", "new_name": "b"})):
        tool = TOOLS[name]
        assert tool.permissions_for(tool.Input.model_validate(base), tool_ctx) == {Permission.WRITE}
        esc = tool.permissions_for(tool.Input.model_validate({**base, "overwrite": True}), tool_ctx)
        assert esc == {Permission.WRITE, Permission.SENSITIVE}


async def test_delete_moves_to_trash(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "proj/sub").mkdir(parents=True)
    (workspace / "proj/sub/f.txt").write_text("keep me")
    tool, args, out = await call("fs_delete", tool_ctx, path="proj/sub/f.txt")
    assert not (workspace / "proj/sub/f.txt").exists()
    assert out.trash_path.startswith(TRASH_DIR_NAME + "/")
    assert (workspace / out.trash_path).read_text() == "keep me"
    assert out.trash_path.endswith("proj/sub/f.txt")
    assert (await tool.verify(args, out, tool_ctx)).status == "passed"

    with pytest.raises(ToolInputInvalid):
        await call("fs_delete", tool_ctx, path="proj")  # non-empty without recursive
    (workspace / "proj/sub/g.txt").write_text("g")
    _, _, out = await call("fs_delete", tool_ctx, path="proj", recursive=True)
    assert not (workspace / "proj").exists() and (workspace / out.trash_path / "sub/g.txt").exists()
    with pytest.raises(NotFoundError):
        await call("fs_delete", tool_ctx, path="proj")


async def test_delete_symlink_removes_link_not_target(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "target.txt").write_text("t")
    (workspace / "link.txt").symlink_to(workspace / "target.txt")
    _, _, out = await call("fs_delete", tool_ctx, path="link.txt")
    assert (workspace / "target.txt").read_text() == "t"
    assert not (workspace / "link.txt").is_symlink()
    assert (workspace / out.trash_path).is_symlink()


async def test_fs_write_append_reports_existing_content_kept(tool_ctx, workspace):
    from app.tools.filesystem.tools import FsWrite, FsWriteInput

    (workspace / "todo.md").write_text("# TODO\n- call bob\n")
    out = await FsWrite().run(FsWriteInput(path="todo.md", content="- buy coffee\n", mode="append"), tool_ctx)
    assert "existing content kept" in out.summary
    assert out.file_lines == 3
    assert (workspace / "todo.md").read_text() == "# TODO\n- call bob\n- buy coffee\n"
