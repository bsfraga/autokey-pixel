"""Pacote de diagnóstico (.zip) para anexar em uma issue ou enviar ao desenvolvedor.

Conteúdo: logs (com caminhos pessoais ocultados), informações do sistema, perfis
exatamente como estão no disco (para enxergar BOM, JSON quebrado etc.), e
``settings.json`` sem valores sensíveis. Nenhuma tecla digitada é registrada.
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from ..config.profile import config_dir
from . import logging_setup

# Aceita separadores repetidos: dentro de JSON/repr a barra invertida aparece duplicada (C:\\\\Users\\\\ana).
_USER_PATH = re.compile(r"(?i)([\\/]+(?:users|home)[\\/]+)([^\\/\s\"'<>|:*?]+)")
_SENSITIVE_KEY = re.compile(r"(?i)token|secret|password|senha")

README = """Pacote de diagnóstico do AutoKey Pixel
======================================

Conteúdo
  system.json           versão, sistema, sessão (X11/Wayland), Qt, telas
  logs/                 log da aplicação (caminhos pessoais ocultados)
  profiles/             perfis exatamente como estão no disco
  profiles/_listagem.json  tamanho, data, se começa com BOM, se o JSON é válido
  settings.json         configurações (valores sensíveis removidos)

Privacidade
  - A sua pasta pessoal aparece como "~" e qualquer outro nome de usuário nos caminhos é trocado por <usuario>.
  - Nenhuma tecla digitada é registrada, só a tecla configurada para repetir.
  - Os perfis contêm apenas hotkeys, tempos e o nome da tecla.

Anexe este arquivo na issue do projeto ou envie diretamente ao desenvolvedor.
"""


def redact(text: str, home: Path | str | None = None) -> str:
    """Hide the user's home directory and the user name inside Users/home paths."""
    home_s = str(home if home is not None else Path.home())
    if len(home_s) > 3:
        backslashed = home_s.replace("/", "\\")
        for variant in {home_s, home_s.replace("\\", "/"), backslashed, backslashed.replace("\\", "\\\\")}:
            text = re.sub(re.escape(variant), "~", text, flags=re.IGNORECASE)
    return _USER_PATH.sub(lambda m: m.group(1) + "<usuario>", text)


def redact_obj(obj, home: Path | str | None = None):
    """Apply :func:`redact` to every string inside nested dicts/lists (before JSON escaping)."""
    if isinstance(obj, str):
        return redact(obj, home)
    if isinstance(obj, dict):
        return {k: redact_obj(v, home) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, home) for v in obj]
    return obj


def _sanitize_settings(raw: str) -> str:
    try:
        data = json.loads(raw.lstrip("﻿"))
    except ValueError:
        return redact(raw)

    def clean(obj):
        if isinstance(obj, dict):
            return {k: ("<removido>" if _SENSITIVE_KEY.search(str(k)) else clean(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [clean(v) for v in obj]
        return obj

    return redact(json.dumps(clean(data), indent=2, ensure_ascii=False))


def _profile_listing(profiles_dir: Path) -> list[dict]:
    out = []
    for path in sorted(profiles_dir.glob("*")) if profiles_dir.exists() else []:
        if not path.is_file():
            continue
        entry: dict = {"arquivo": path.name}
        try:
            raw = path.read_bytes()
            entry.update(
                tamanho=len(raw),
                modificado=datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
                comeca_com_bom=raw.startswith(b"\xef\xbb\xbf"),
            )
            try:
                data = json.loads(raw.decode("utf-8-sig"))
                entry["json_valido"] = isinstance(data, dict)
                if not isinstance(data, dict):
                    entry["problema"] = f"conteúdo é {type(data).__name__}, esperado objeto"
            except (ValueError, UnicodeDecodeError) as exc:
                entry.update(json_valido=False, problema=f"{type(exc).__name__}: {exc}")
        except OSError as exc:
            entry["problema"] = f"{type(exc).__name__}: {exc}"
        out.append(entry)
    return out


def default_filename(now: datetime | None = None) -> str:
    return f"autokey-pixel-diagnostico-{(now or datetime.now()):%Y%m%d-%H%M%S}.zip"


def default_export_dir() -> Path:
    desktop = Path.home() / "Desktop"
    return desktop if desktop.is_dir() else Path.home()


def create_bundle(dest: Path | None = None, root: Path | None = None, now: datetime | None = None) -> Path:
    """Write the diagnostic .zip. ``dest`` may be a file (``*.zip``) or a directory."""
    base = root or config_dir()
    dest = Path(dest) if dest else default_export_dir()
    if dest.suffix.lower() != ".zip":
        dest = dest / default_filename(now)
    dest.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("LEIA-ME.txt", README)
        info = redact_obj(logging_setup.system_info(base))
        z.writestr("system.json", redact(json.dumps(info, indent=2, ensure_ascii=False, default=str)))
        logs = logging_setup.log_dir(base)
        for path in sorted(logs.glob("*")) if logs.exists() else []:
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                z.writestr(f"logs/{path.name}", redact(text))
        profiles = base / "profiles"
        for path in sorted(profiles.glob("*")) if profiles.exists() else []:
            if path.is_file():
                z.writestr(f"profiles/{path.name}", path.read_bytes())
        z.writestr("profiles/_listagem.json",
                   json.dumps(_profile_listing(profiles), indent=2, ensure_ascii=False))
        for name in ("settings.json", logging_setup.LOG_SETTINGS_FILE):
            f = base / name
            if f.is_file():
                z.writestr(name, _sanitize_settings(f.read_text(encoding="utf-8", errors="replace")))
    logging_setup.log.info("Pacote de diagnóstico gerado em %s", dest)
    return dest


def summary_text(root: Path | None = None, tail: int = 40) -> str:
    """Short text to paste into an issue: system info + last log lines."""
    base = root or config_dir()
    lines = [f"{k}: {v}" for k, v in logging_setup.system_info(base).items() if v not in (None, {}, [])]
    log_file = logging_setup.log_dir(base) / logging_setup.LOG_FILE
    try:
        last = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-tail:]
    except OSError:
        last = ["(sem log)"]
    return redact("\n".join(lines + ["", f"--- últimas {len(last)} linhas do log ---", *last]))
