"""The repo / backend root helper: every file-relative lookup goes through it, so moving folders cannot
silently point a lookup at the wrong directory."""

from pathlib import Path

from algo_dashboard import paths


def test_backend_root_holds_the_python_project():
    assert (paths.BACKEND_ROOT / "pyproject.toml").is_file()
    assert (paths.BACKEND_ROOT / "src" / "algo_dashboard" / "paths.py").is_file()
    assert (paths.BACKEND_ROOT / "tests" / "test_paths.py").is_file()


def test_repo_root_holds_docs_and_frontend():
    assert (paths.REPO_ROOT / "docs" / "research").is_dir()
    assert (paths.REPO_ROOT / "Makefile").is_file()
    assert (paths.FRONTEND_ROOT / "package.json").is_file()
    assert paths.BACKEND_ROOT.is_relative_to(paths.REPO_ROOT)


def test_find_up_walks_to_the_nearest_marker(tmp_path):
    (tmp_path / "Makefile").write_text("")
    (tmp_path / "docs").mkdir()
    deep = tmp_path / "backend" / "src" / "pkg"
    deep.mkdir(parents=True)
    (tmp_path / "backend" / "pyproject.toml").write_text("")
    assert paths.find_up(deep, "pyproject.toml") == tmp_path / "backend"
    assert paths.find_up(deep, "Makefile", "docs") == tmp_path
    assert paths.find_up(Path("/"), "no-such-marker-xyz") is None
