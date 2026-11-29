"""User profiles persisted as JSON: %APPDATA%\\AutoKeyPixel\\profiles no Windows, ~/.config/AutoKeyPixel/profiles no Linux."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from ..core import timing
from ..platform import keys

log = logging.getLogger(__name__)

DEFAULT_PROFILE = "Padrão"

# 1: tecla guardada como Virtual Key do Windows (``key_vk``); 2: ``key_id`` portátil.
PROFILE_VERSION = 2

# Arquivos JSON editados no Bloco de Notas ou gravados pelo PowerShell costumam
# começar com BOM UTF-8; "utf-8-sig" aceita com e sem BOM.
READ_ENCODING = "utf-8-sig"

_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}

LIMITS = {
    "interval_ms": (10, 60_000),
    "hold_ms": (1, 5_000),
    "repeat_limit": (0, 1_000_000),
}


@dataclass
class Profile:
    version: int = PROFILE_VERSION
    capture_hotkey: str = "ctrl+shift+c"
    toggle_hotkey: str = "f6"
    stop_hotkey: str = "f12"
    key_id: str = "e"  # nome portátil: "e", "f5", "space" (ver platform/keys.py)
    key_name: str = "E"
    send_mode: str = "scancode"  # or "vk"
    interval_ms: int = 100
    hold_ms: int = 50
    interval_jitter_ms: int = 15
    hold_jitter_ms: int = 10
    distribution: str = timing.UNIFORM
    repeat_limit: int = 0  # 0 = infinite
    always_on_top: bool = False

    def normalized(self) -> "Profile":
        """Return a copy with every value clamped to its valid range."""
        p = Profile(**asdict(self))
        for name, (lo, hi) in LIMITS.items():
            setattr(p, name, int(min(hi, max(lo, int(getattr(p, name))))))
        p.interval_jitter_ms = int(
            min(timing.max_jitter(p.interval_ms), max(0, int(p.interval_jitter_ms)))
        )
        p.hold_jitter_ms = int(min(timing.max_jitter(p.hold_ms), max(0, int(p.hold_jitter_ms))))
        if p.distribution not in timing.DISTRIBUTIONS:
            p.distribution = timing.UNIFORM
        if p.send_mode not in ("scancode", "vk"):
            p.send_mode = "scancode"
        p.version = PROFILE_VERSION
        p.key_id = keys.normalize_key_id(p.key_id)
        if not keys.is_valid_key_id(p.key_id):
            p.key_id = ""
        return p

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        return cls.from_dict_checked(data)[0]

    @classmethod
    def from_dict_checked(cls, data: dict) -> tuple["Profile", list[str]]:
        """Build a profile field by field; return it with a warning per ignored/adjusted field.

        A bad value only resets *that* field to its default instead of
        discarding the whole profile.
        """
        warnings: list[str] = []
        defaults = cls()
        values: dict = {}
        data, migration = migrate(data)
        warnings.extend(migration)
        for f in fields(cls):
            if f.name not in data:
                continue
            raw = data[f.name]
            default = getattr(defaults, f.name)
            try:
                if isinstance(default, bool):
                    if not isinstance(raw, bool):
                        raise ValueError("esperado verdadeiro/falso")
                    values[f.name] = raw
                elif isinstance(default, int):
                    if isinstance(raw, bool):
                        raise ValueError("esperado número inteiro")
                    values[f.name] = int(raw)
                else:
                    if not isinstance(raw, str):
                        raise ValueError("esperado texto")
                    values[f.name] = raw
            except (TypeError, ValueError, OverflowError) as exc:
                warnings.append(f"Campo “{f.name}” ignorado ({exc}); usado o padrão.")
        profile = cls(**values)
        normalized = profile.normalized()
        for f in fields(cls):
            before, after = getattr(profile, f.name), getattr(normalized, f.name)
            if before != after:
                warnings.append(f"Campo “{f.name}” ajustado de {before!r} para {after!r}.")
        return normalized, warnings


def migrate(data: dict) -> tuple[dict, list[str]]:
    """Bring a profile dict of any older version up to ``PROFILE_VERSION``.

    v1 -> v2: ``key_vk`` (Virtual Key do Windows) vira ``key_id`` portátil. A tabela é
    dado puro, então o perfil migra igual em qualquer sistema; teclas sem nome portátil
    viram ``vk:0xNN`` e continuam funcionando no Windows.
    """
    data = dict(data)
    warnings: list[str] = []
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        version = 1
    if version < 2 and "key_id" not in data and "key_vk" in data:
        raw = data["key_vk"]
        if isinstance(raw, int) and not isinstance(raw, bool):
            data["key_id"] = keys.key_id_from_vk(raw)
        else:
            warnings.append("Campo “key_vk” ignorado (esperado número inteiro); usado o padrão.")
    data.pop("key_vk", None)
    # perfil sem o nome da tecla (todo v1 anterior ao campo, ou editado à mão): derivar do
    # key_id, senão a tela mostraria o padrão "E" enquanto o app enviaria outra tecla
    if not data.get("key_name") and isinstance(data.get("key_id"), str) and data["key_id"]:
        data["key_name"] = keys.display_name(data["key_id"])
    data["version"] = PROFILE_VERSION
    return data, warnings


def config_dir() -> Path:
    """Pasta de configuração: ``%APPDATA%`` no Windows, ``$XDG_CONFIG_HOME`` (ou ``~/.config``) no Linux.

    Equivale ao ``QStandardPaths.GenericConfigLocation``, sem carregar o Qt (o modo
    ``--diagnostics`` roda sem interface).
    """
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(Path.home(), "AppData", "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config")
        if not os.path.isabs(base):  # a especificação XDG manda ignorar caminhos relativos
            base = os.path.join(Path.home(), ".config")
    return Path(base) / "AutoKeyPixel"


@dataclass
class LoadResult:
    """Outcome of loading a profile, including why it may have fallen back to defaults."""

    profile: Profile
    path: Path
    exists: bool = True
    unreadable: bool = False  # file exists but could not be used at all
    warnings: list[str] = field(default_factory=list)
    backup: Path | None = None  # copy kept when the file was unreadable

    @property
    def problem(self) -> bool:
        return self.unreadable or bool(self.warnings)

    def message(self) -> str:
        if self.unreadable:
            extra = f" Uma cópia do arquivo original foi guardada em {self.backup.name}." if self.backup else ""
            return f"Não foi possível ler {self.path.name}: usados os valores padrão.{extra} " + " ".join(self.warnings)
        return f"Perfil {self.path.stem}: " + " ".join(self.warnings)


def _atomic_write(path: Path, text: str) -> None:
    """Write ``text`` as UTF-8 (no BOM) via a temp file + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class ProfileStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or config_dir()
        self.profiles_dir = self.root / "profiles"
        self.settings_file = self.root / "settings.json"

    @staticmethod
    def _safe(name: str) -> str:
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
        if cleaned.split(".")[0].upper() in _WINDOWS_RESERVED:
            cleaned = f"_{cleaned}"
        return cleaned or DEFAULT_PROFILE

    def _path(self, name: str) -> Path:
        return self.profiles_dir / f"{self._safe(name)}.json"

    def names(self) -> list[str]:
        found = sorted(p.stem for p in self.profiles_dir.glob("*.json")) if self.profiles_dir.exists() else []
        if DEFAULT_PROFILE not in found:
            found.insert(0, DEFAULT_PROFILE)
        return found

    def _keep_backup(self, path: Path) -> Path | None:
        """Copy an unreadable file next to itself so it can never be lost."""
        for i in range(0, 1000):
            backup = path.with_name(path.name + (".bak" if i == 0 else f".bak{i}"))
            if not backup.exists():
                try:
                    shutil.copy2(path, backup)
                except OSError:
                    log.exception("Não foi possível copiar %s para %s", path, backup)
                    return None
                return backup
        return None

    def load_result(self, name: str) -> LoadResult:
        path = self._path(name)
        if not path.exists():
            log.info("Perfil %s não existe em %s; usando padrões.", name, path)
            return LoadResult(Profile(), path, exists=False)
        try:
            data = json.loads(path.read_text(encoding=READ_ENCODING))
            if not isinstance(data, dict):
                raise ValueError(f"o conteúdo deveria ser um objeto JSON, não {type(data).__name__}")
        except (OSError, ValueError) as exc:  # ValueError covers JSONDecodeError/UnicodeDecodeError
            log.error("Perfil %s ilegível (%s): %s", name, path, exc)
            res = LoadResult(Profile(), path, unreadable=True, warnings=[f"{type(exc).__name__}: {exc}"])
            res.backup = self._keep_backup(path)
            return res
        profile, warnings = Profile.from_dict_checked(data)
        for w in warnings:
            log.warning("Perfil %s: %s", name, w)
        log.info("Perfil %s carregado de %s (%d aviso(s)).", name, path, len(warnings))
        return LoadResult(profile, path, warnings=warnings)

    def load(self, name: str) -> Profile:
        return self.load_result(name).profile

    def save(self, name: str, profile: Profile) -> str:
        name = self._safe(name)
        _atomic_write(self._path(name), profile.normalized().to_json())
        log.info("Perfil %s salvo em %s.", name, self._path(name))
        return name

    def delete(self, name: str) -> None:
        try:
            self._path(name).unlink()
        except FileNotFoundError:
            pass

    def last_used(self) -> str:
        try:
            data = json.loads(self.settings_file.read_text(encoding=READ_ENCODING))
        except (OSError, ValueError) as exc:
            if self.settings_file.exists():
                log.error("settings.json ilegível (%s): %s", self.settings_file, exc)
            return DEFAULT_PROFILE
        if not isinstance(data, dict):
            log.error("settings.json ilegível (%s): conteúdo não é um objeto JSON.", self.settings_file)
            return DEFAULT_PROFILE
        return str(data.get("last_profile") or DEFAULT_PROFILE)

    def set_last_used(self, name: str) -> None:
        _atomic_write(self.settings_file, json.dumps({"last_profile": self._safe(name)}, ensure_ascii=False))
