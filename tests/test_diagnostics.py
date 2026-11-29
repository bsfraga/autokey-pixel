import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from autokey_pixel.core import diagnostics as dg
from autokey_pixel.core import logging_setup as ls

BOM = b"\xef\xbb\xbf"


def test_redact_hides_user_name_in_paths():
    out = dg.redact(r"C:\Users\Fraga\AppData\Roaming e /home/fraga/.config e /Users/Ana/x", home="/nada")
    assert "Fraga" not in out and "fraga" not in out and "Ana" not in out
    assert r"C:\Users\<usuario>\AppData" in out and "/home/<usuario>/.config" in out


def test_redact_hides_home_dir():
    assert dg.redact("abrindo /srv/gente/maria/doc.txt", home="/srv/gente/maria") == "abrindo ~/doc.txt"
    assert dg.redact(r"D:\pessoas\João\a", home=r"D:\pessoas\João") == r"~\a"


def _make_config(tmp_path: Path) -> Path:
    root = tmp_path / "AutoKeyPixel"
    (root / "profiles").mkdir(parents=True)
    (root / "logs").mkdir()
    (root / "logs" / ls.LOG_FILE).write_text(
        "2026-11-29 INFO lendo C:\\Users\\Fraga\\AppData\\Roaming\\AutoKeyPixel\\x.json\n", encoding="utf-8")
    (root / "profiles" / "Bom.json").write_bytes(BOM + json.dumps({"interval_ms": 200}).encode())
    (root / "profiles" / "Quebrado.json").write_bytes(b"{nao e json")
    (root / "settings.json").write_text(
        json.dumps({"last_profile": "Bom", "restore_token": "SEGREDO123"}), encoding="utf-8")
    return root


def test_bundle_contents(tmp_path):
    root = _make_config(tmp_path)
    path = dg.create_bundle(tmp_path / "saida", root=root)
    assert path.suffix == ".zip" and path.parent == tmp_path / "saida"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert {"LEIA-ME.txt", "system.json", "logs/" + ls.LOG_FILE, "profiles/Bom.json",
                "profiles/Quebrado.json", "profiles/_listagem.json", "settings.json"} <= names
        assert json.loads(z.read("system.json"))["app_version"]
        log_text = z.read("logs/" + ls.LOG_FILE).decode()
        assert "Fraga" not in log_text and "<usuario>" in log_text
        assert z.read("profiles/Bom.json").startswith(BOM)  # perfil exatamente como no disco
        listing = {e["arquivo"]: e for e in json.loads(z.read("profiles/_listagem.json"))}
        assert listing["Bom.json"]["comeca_com_bom"] is True and listing["Bom.json"]["json_valido"] is True
        assert listing["Quebrado.json"]["json_valido"] is False
        settings = z.read("settings.json").decode()
        assert "SEGREDO123" not in settings and "Bom" in settings


def test_bundle_to_explicit_file(tmp_path):
    root = _make_config(tmp_path)
    dest = tmp_path / "meu" / "diag.zip"
    assert dg.create_bundle(dest, root=root) == dest and dest.exists()


def test_summary_text_has_system_and_log_tail(tmp_path):
    text = dg.summary_text(_make_config(tmp_path))
    assert "app_version" in text and "últimas" in text and "Fraga" not in text


def test_cli_diagnostics_runs_without_display(tmp_path):
    """--diagnostics gera o zip sem abrir janela nem importar Qt."""
    env = {**os.environ, "APPDATA": str(tmp_path / "cfg"), "HOME": str(tmp_path / "home"),
           "XDG_CONFIG_HOME": str(tmp_path / "cfg"), "PYTHONPATH": str(Path(__file__).parents[1])}
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    out = tmp_path / "saida.zip"
    res = subprocess.run([sys.executable, "-m", "autokey_pixel.main", "--diagnostics", str(out)],
                         env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert out.exists() and "Diagnóstico gerado" in res.stdout
    with zipfile.ZipFile(out) as z:
        assert "system.json" in z.namelist()
        log_name = next(n for n in z.namelist() if n.startswith("logs/") and n.endswith(".log")
                        and "faulthandler" not in n)
        assert "iniciando" in z.read(log_name).decode()  # o próprio início ficou registrado


def test_parse_args():
    from autokey_pixel.main import parse_args

    o = parse_args(["--debug", "--diagnostics", "x.zip", "-style", "fusion"])
    assert o.debug and o.diagnostics == Path("x.zip") and o.rest == ["-style", "fusion"]
    assert parse_args(["--diagnostics"]).diagnostics is None
    assert parse_args([]).diagnostics is False


def test_redact_handles_json_escaped_backslashes():
    """Regressão (validação no Windows 11): em JSON a barra invertida aparece duplicada."""
    escaped = json.dumps({"p": r"C:\Users\tester\AppData\Roaming\AutoKeyPixel"})
    assert "tester" not in dg.redact(escaped, home=r"C:\Users\tester")
    assert "tester" not in dg.redact(escaped, home="/nada")  # mesmo sem conhecer a pasta pessoal


def test_system_json_does_not_leak_user_name(tmp_path):
    root = tmp_path / "Users" / "tester" / "AppData" / "Roaming" / "AutoKeyPixel"
    (root / "logs").mkdir(parents=True)
    path = dg.create_bundle(tmp_path / "saida", root=root)
    with zipfile.ZipFile(path) as z:
        system = z.read("system.json").decode()
        assert "pasta_de_configuracao" in system and "<usuario>" in system
        for name in z.namelist():
            if name.endswith((".json", ".txt", ".log")):
                assert "tester" not in z.read(name).decode(errors="replace"), name
