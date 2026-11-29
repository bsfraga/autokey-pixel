"""Configurações globais (não são do perfil): ``settings.json`` na pasta de configuração.

O arquivo é compartilhado por quem guarda algo global (último perfil usado, auto-update).
Cada gravação lê o que já existe e muda só as chaves pedidas, então nenhum módulo apaga a
chave do outro; chaves desconhecidas (de versões futuras) são preservadas.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .profile import READ_ENCODING, _atomic_write, config_dir

log = logging.getLogger(__name__)

DEFAULTS: dict = {
    "auto_update": True,  # checar e baixar atualizações sozinho
    "last_check": 0.0,  # epoch da última checagem concluída
    "next_check": 0.0,  # não checar antes disto (limite de requisições estourado)
    "etag": "",  # ETag da última resposta de /releases/latest
    "latest_release": None,  # última versão conhecida (dados mínimos), para quando vier 304
    "pending_update": None,  # {"version", "path", "sha256"}: baixada e verificada, falta instalar
}


class SettingsStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or config_dir()
        self.path = self.root / "settings.json"

    def read(self) -> dict:
        """Conteúdo bruto do arquivo; ``{}`` se não existir ou estiver ilegível."""
        try:
            data = json.loads(self.path.read_text(encoding=READ_ENCODING))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.error("settings.json ilegível (%s): %s", self.path, exc)
            return {}
        if not isinstance(data, dict):
            log.error("settings.json ilegível (%s): conteúdo não é um objeto JSON.", self.path)
            return {}
        return data

    def get(self, key: str):
        data = self.read()
        if key in data:
            return data[key]
        return DEFAULTS.get(key)

    def get_bool(self, key: str) -> bool:
        value = self.get(key)
        return value if isinstance(value, bool) else bool(DEFAULTS.get(key))

    def get_float(self, key: str) -> float:
        value = self.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return float(DEFAULTS.get(key) or 0.0)
        return float(value)

    def update(self, **values) -> None:
        data = self.read()
        data.update(values)
        _atomic_write(self.path, json.dumps(data, indent=2, ensure_ascii=False))
