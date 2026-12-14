from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core.errors import ValidationFailure
from app.skills.builtin import load_builtin_skills
from app.skills.runner import SkillRunner
from app.skills.templating import validate_inputs
from tests.unit.test_skills_runner import FakeExecutor

ALLOWED_TOOLS = {"fs_list", "fs_read", "fs_write", "fs_create_dir", "fs_move", "terminal_run", "run_tests", "run_build"}


def test_builtin_skills_parse() -> None:
    skills = {s.name: s for s in load_builtin_skills()}
    assert set(skills) == {
        "create_python_venv",
        "organize_folder_by_extension",
        "generate_markdown_report",
        "run_project_tests",
        "setup_cpp_project",
    }
    for s in skills.values():
        assert {st.tool for st in s.steps} <= ALLOWED_TOOLS
        assert s.validation.checks, s.name
        validate_inputs(s.input_schema, s.validation.sample_inputs)  # samples are valid inputs
    assert skills["create_python_venv"].steps[1].args["command"].startswith("python3 -m venv")
    cpp_tools = [st.tool for st in skills["setup_cpp_project"].steps]
    assert cpp_tools[-1] == "run_build" and "fs_create_dir" in cpp_tools
    written = [st.args["path"] for st in skills["setup_cpp_project"].steps if st.tool == "fs_write"]
    assert any(p.endswith("CMakeLists.txt") for p in written) and any(p.endswith("src/main.cpp") for p in written)
    assert any("tests/" in p for p in written)


@pytest.mark.parametrize(
    ("name", "inputs"),
    [
        ("generate_markdown_report", {"path": "out/r.md", "title": "T", "body": "B"}),
        ("setup_cpp_project", {"project_dir": "cpp", "project_name": "hello"}),
        ("create_python_venv", {"project_dir": "py"}),
        ("organize_folder_by_extension", {"folder": "dl", "extension": "pdf", "files": ["a.pdf", "b.pdf"]}),
        ("run_project_tests", {"path": "proj"}),
    ],
)
async def test_builtin_skills_run_with_fake_executor(name: str, inputs: dict[str, Any]) -> None:
    skill = next(s for s in load_builtin_skills() if s.name == name)

    class Ex(FakeExecutor):
        async def __call__(self, tool: str, args: dict[str, Any]) -> Any:
            out = await super().__call__(tool, args)
            if tool == "terminal_run":  # simulate venv creation
                self.files[f"{args['cwd']}/{args['command'].split()[-1]}/pyvenv.cfg"] = "home = /usr"
            if tool == "run_tests":
                assert "runner" not in args  # optional input omitted -> argument dropped
                out.exit_code = 0
            return out

    ex = Ex()
    ex.dirs.add(str(inputs.get("folder", "")))  # pre-existing folder to organize
    report = await SkillRunner(ex).run(skill, inputs)
    assert report.success, report.error


def test_command_injection_inputs_rejected() -> None:
    venv = next(s for s in load_builtin_skills() if s.name == "create_python_venv")
    with pytest.raises(ValidationFailure):
        validate_inputs(venv.input_schema, {"project_dir": "p", "venv_name": "x; rm -rf /"})


def test_invalid_builtin_file_strict_and_lenient(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("name: broken\ndescription: x\nsteps: []\n")
    with pytest.raises(ValidationFailure):
        load_builtin_skills(directory=tmp_path)
    assert load_builtin_skills(directory=tmp_path, strict=False) == []
