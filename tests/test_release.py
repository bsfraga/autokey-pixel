"""Pipeline de release (#9): versões coerentes, corpo do rascunho, selftest e CLI."""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from autokey_pixel import __version__
from autokey_pixel import main as main_mod

ROOT = Path(__file__).resolve().parents[1]


def test_version_matches_pyproject():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r'^version = "([^"]+)"', text, re.MULTILINE).group(1)
    assert declared == __version__, "aumente __version__ e pyproject.toml juntos"


def test_version_is_a_valid_release_tag():
    from packaging.version import Version  # noqa: PLC0415

    assert Version(__version__)


def _load_body_module():
    spec = importlib.util.spec_from_file_location("release_body", ROOT / ".github/scripts/release_body.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_release_body_has_notes_sums_and_checklist_tasks():
    mod = _load_body_module()
    checklist = (ROOT / "docs/RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    notes = (ROOT / ".github/release-notes.md").read_text(encoding="utf-8")
    body = mod.build_body("v9.9.9", "abc123  AutoKeyPixel.exe", notes, checklist)
    assert "v9.9.9" in body and "abc123  AutoKeyPixel.exe" in body
    assert "- [ ]" in body  # lista de tarefas marcável na página do rascunho
    assert "Download" in body and "AppImage" in body


def test_checklist_covers_the_documented_areas():
    text = (ROOT / "docs/RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    for area in ("Perfil", "Captura de pixel", "Repetição", "Limites", "Hotkeys", "Windows",
                 "Linux", "Auto-update", "Diagnóstico"):
        assert area in text, area


def test_workflows_never_publish_directly():
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "--draft" in release
    assert "gh release create" in release
    build = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    assert "gh release" not in build  # o build só compila e testa
    assert "workflow_call" in build


def test_selftest_runs_a_real_repetition():
    from autokey_pixel.core import selftest

    assert selftest._check_repeat().startswith("3 ciclos")


def test_selftest_out_file_receives_the_result(tmp_path, monkeypatch):
    out = tmp_path / "sub" / "selftest.txt"
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    code = main_mod.main(["autokey", "--selftest", "--selftest-out", str(out)])
    text = out.read_text(encoding="utf-8")
    assert code == 0, text
    assert "repetição" in text and text.strip().endswith("selftest ok")


def test_parse_selftest_out():
    opts = main_mod.parse_args(["--selftest", "--selftest-out", "x.txt"])
    assert opts.selftest and opts.selftest_out == Path("x.txt")
