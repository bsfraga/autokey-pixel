"""Auto-update a partir das Releases do GitHub.

Desenho (issue #10), em poucas palavras:

* ``check`` consulta ``/releases/latest`` (que ignora rascunhos e pré-lançamentos) no máximo
  a cada 24 h, respeitando o limite de requisições do GitHub e sem insistir quando ele estoura.
* ``download`` baixa o asset da plataforma, confere tamanho e **SHA256** (o ``digest`` do
  próprio GitHub, ou o ``SHA256SUMS`` da Release) e só aceita HTTPS em hosts do GitHub.
* ``install`` troca o executável: no Windows renomeia o ``.exe`` em uso para ``.old`` (o
  Windows deixa renomear um .exe em execução) e põe o novo no lugar, revertendo se falhar;
  no AppImage substitui o arquivo de forma atômica. Flatpak e pasta sem permissão de
  escrita só abrem a página da Release.

O digest garante integridade, não autenticidade (quem controla a conta do GitHub controla
os dois); assinatura é uma evolução futura. Nenhum token é embutido.

Tudo que toca a rede passa por um ``Transport`` injetável, então os testes rodam sem rede.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlparse

from packaging.version import InvalidVersion, Version

from .. import __version__
from ..config.settings import SettingsStore

log = logging.getLogger(__name__)

REPO = "bsfraga/autokey-pixel"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
ALLOWED_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
ASSET_BY_PLATFORM = {
    "windows": "AutoKeyPixel.exe",
    "linux": "AutoKeyPixel-linux-x86_64.AppImage",
}
SUMS_ASSET = "SHA256SUMS"
CHECK_INTERVAL_S = 24 * 3600
TIMEOUT_S = 20
MAX_API_BYTES = 2_000_000
MAX_DOWNLOAD_BYTES = 400 * 1024 * 1024
CHUNK = 256 * 1024

# resultados de check()
DISABLED, TOO_SOON, UP_TO_DATE, AVAILABLE, RATE_LIMITED, OFFLINE, ERROR = (
    "disabled", "too_soon", "up_to_date", "available", "rate_limited", "offline", "error",
)


class UpdateError(Exception):
    """Falha esperada do updater (rede, digest errado, sem permissão...)."""


class TlsError(ConnectionError):
    """O certificado do servidor não pôde ser verificado (não é "sem rede")."""


# ------------------------------------------------------------------ transporte
class Response(Protocol):
    status: int
    headers: dict[str, str]

    def read(self, n: int = -1) -> bytes: ...
    def close(self) -> None: ...


Transport = Callable[[str, dict[str, str]], Response]


def is_allowed_url(url: str) -> bool:
    """Somente HTTPS, porta padrão e host do GitHub; nada de usuário/senha na URL."""
    try:
        parts = urlparse(url)
        return (
            parts.scheme == "https"
            and parts.hostname in ALLOWED_HOSTS
            and parts.port in (None, 443)
            and not parts.username
            and not parts.password
        )
    except ValueError:
        return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Cada redirecionamento também precisa cair num host permitido."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        if not is_allowed_url(newurl):
            raise UpdateError(f"redirecionamento para endereço não permitido: {urlparse(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _UrllibResponse:
    def __init__(self, raw, status: int, headers: dict[str, str]) -> None:
        self._raw, self.status, self.headers = raw, status, headers

    def read(self, n: int = -1) -> bytes:
        return self._raw.read(n)

    def close(self) -> None:
        self._raw.close()


def default_transport(url: str, headers: dict[str, str]) -> Response:
    """GET via urllib. Respostas 304/403/429 voltam como resposta (não exceção)."""
    if not is_allowed_url(url):
        raise UpdateError(f"endereço não permitido: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": f"AutoKeyPixel/{__version__}", **headers})
    last: Exception | None = None
    for context in _ssl_contexts():
        opener = urllib.request.build_opener(_SafeRedirect, urllib.request.HTTPSHandler(context=context))
        try:
            raw = opener.open(req, timeout=TIMEOUT_S)
            return _UrllibResponse(raw, raw.status, {k.lower(): v for k, v in raw.headers.items()})
        except urllib.error.HTTPError as exc:
            return _UrllibResponse(exc, exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()})
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, ssl.SSLCertVerificationError):
                log.warning("Certificado não verificado com o repositório de certificados atual: %s", reason)
                last = reason
                continue  # tenta de novo com o pacote de certificados embutido (certifi)
            raise ConnectionError(str(reason)) from exc
    raise TlsError(
        f"não foi possível verificar o certificado do GitHub ({last}); confira a data e a hora do sistema"
    ) from last


def _ssl_contexts() -> list[ssl.SSLContext]:
    """Contexto do sistema primeiro; depois o do certifi. Num Windows limpo o repositório do
    sistema pode ainda não ter a raiz do GitHub (o Windows a baixa sob demanda), o que dava
    CERTIFICATE_VERIFY_FAILED na primeira checagem (achado no teste manual)."""
    contexts = [ssl.create_default_context()]
    try:
        import certifi  # noqa: PLC0415

        contexts.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:  # noqa: BLE001 - certifi é um reforço; sem ele só o contexto do sistema
        pass
    return contexts


# --------------------------------------------------------------------- modelo
@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    asset_name: str
    url: str
    size: int
    sha256: str | None  # do digest do GitHub; None => ler do SHA256SUMS
    sums_url: str | None
    page_url: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    @classmethod
    def from_dict(cls, data: object) -> "UpdateInfo | None":
        try:
            assert isinstance(data, dict)
            return cls(**{k: data[k] for k in cls.__dataclass_fields__})
        except (AssertionError, KeyError, TypeError):
            return None


@dataclass
class CheckResult:
    status: str
    info: UpdateInfo | None = None
    message: str = ""
    latest: str = ""


def platform_key() -> str:
    return "windows" if sys.platform == "win32" else "linux" if sys.platform.startswith("linux") else ""


def parse_version(text: str) -> Version | None:
    try:
        return Version(str(text).strip().lstrip("vV"))
    except InvalidVersion:
        return None


def parse_release(data: object, current: str, plat: str) -> UpdateInfo | None:
    """UpdateInfo se ``data`` (resposta de /releases/latest) é mais nova que ``current`` e tem
    o asset da plataforma; ``None`` se não há o que atualizar. Levanta UpdateError se a
    resposta é inválida."""
    if not isinstance(data, dict) or not isinstance(data.get("tag_name"), str):
        raise UpdateError("resposta do GitHub sem tag_name")
    if data.get("draft") or data.get("prerelease"):
        return None  # /latest já ignora, mas não custa conferir
    latest, mine = parse_version(data["tag_name"]), parse_version(current)
    if latest is None:
        raise UpdateError(f"versão inválida na Release: {data['tag_name']!r}")
    if mine is None or latest <= mine:
        return None
    wanted = ASSET_BY_PLATFORM.get(plat)
    assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
    asset = assets.get(wanted)
    if not asset:
        log.info("Release %s não tem o arquivo %s para esta plataforma.", data["tag_name"], wanted)
        return None
    url = asset.get("browser_download_url")
    if not isinstance(url, str) or not is_allowed_url(url):
        raise UpdateError("endereço de download inválido na Release")
    digest = asset.get("digest")
    sha = digest.split(":", 1)[1].lower() if isinstance(digest, str) and digest.lower().startswith("sha256:") else None
    sums = assets.get(SUMS_ASSET)
    sums_url = sums.get("browser_download_url") if sums else None
    if sums_url and not is_allowed_url(sums_url):
        sums_url = None
    size = asset.get("size")
    page = data.get("html_url") if isinstance(data.get("html_url"), str) and is_allowed_url(data["html_url"]) else RELEASES_PAGE
    return UpdateInfo(
        version=str(latest), tag=data["tag_name"], asset_name=wanted, url=url,
        size=int(size) if isinstance(size, int) and not isinstance(size, bool) else 0,
        sha256=sha, sums_url=sums_url, page_url=page,
    )


# ---------------------------------------------------------------------- check
def _read_limited(resp: Response, limit: int) -> bytes:
    body = resp.read(limit + 1)
    if len(body) > limit:
        raise UpdateError("resposta grande demais")
    return body


def check(
    settings: SettingsStore,
    current: str = __version__,
    transport: Transport = default_transport,
    now: Callable[[], float] = time.time,
    force: bool = False,
    plat: str | None = None,
) -> CheckResult:
    """Consulta o GitHub se estiver na hora (ou ``force``). Nunca levanta: erro vira status.

    Sem ``force``, respeita ``auto_update`` desligado (nenhuma chamada de rede) e o
    intervalo de 24 h. ``force`` (botão "Verificar agora") ignora essas duas travas, mas
    ainda respeita o limite estourado do GitHub.
    """
    plat = plat or platform_key()
    t = now()
    if not force:
        if not settings.get_bool("auto_update"):
            log.info("Atualização automática desligada: nenhuma checagem feita.")
            return CheckResult(DISABLED)
        if t - settings.get_float("last_check") < CHECK_INTERVAL_S:
            log.info("Última checagem há menos de 24 h; pulando.")
            return CheckResult(TOO_SOON)
    if t < settings.get_float("next_check"):
        wait = int(settings.get_float("next_check") - t)
        log.warning("Limite de requisições do GitHub ainda em vigor; tente de novo em %d s.", wait)
        return CheckResult(RATE_LIMITED, message=f"Limite do GitHub atingido; tente de novo em {wait // 60 + 1} min.")

    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    etag = settings.get("etag")
    if isinstance(etag, str) and etag and settings.get("latest_release") is not None and not force:
        headers["If-None-Match"] = etag
    log.info("Checando atualização (versão atual %s)…", current)
    try:
        resp = transport(API_URL, headers)
    except TlsError as exc:
        log.error("Certificado do GitHub não verificado: %s", exc)
        return CheckResult(ERROR, message=f"Não foi possível verificar o certificado do GitHub. Confira a data e a hora do sistema. ({exc})")
    except ConnectionError as exc:
        log.warning("Sem rede para checar atualização: %s", exc)
        return CheckResult(OFFLINE, message="Sem conexão para verificar atualizações.")
    except UpdateError as exc:
        log.error("Checagem recusada: %s", exc)
        return CheckResult(ERROR, message=str(exc))
    try:
        status = resp.status
        log.info("GitHub respondeu %s (restam %s requisições).", status, resp.headers.get("x-ratelimit-remaining", "?"))
        if status in (403, 429):
            reset = _int(resp.headers.get("x-ratelimit-reset"))
            retry_after = _int(resp.headers.get("retry-after"))
            until = float(reset) if reset else t + (retry_after or 3600)
            settings.update(next_check=max(until, t + 60))
            log.warning("Limite de requisições atingido; sem novas tentativas até %s.", time.strftime("%H:%M:%S", time.localtime(until)))
            return CheckResult(RATE_LIMITED, message="Limite do GitHub atingido; tentaremos mais tarde.")
        if status == 304:
            settings.update(last_check=t)
            cached = UpdateInfo.from_dict(settings.get("latest_release"))
            return _from_cached(cached, current, plat)
        if status != 200:
            return CheckResult(ERROR, message=f"O GitHub respondeu {status}.")
        try:
            data = json.loads(_read_limited(resp, MAX_API_BYTES))
        except ValueError as exc:
            raise UpdateError("resposta do GitHub não é JSON válido") from exc
        info = parse_release(data, current, plat)
        latest_tag = data.get("tag_name", "") if isinstance(data, dict) else ""
        settings.update(
            last_check=t, next_check=0.0, etag=resp.headers.get("etag", ""),
            latest_release=info.to_dict() if info else None,
        )
        if info:
            log.info("Atualização disponível: %s (atual %s).", info.version, current)
            return CheckResult(AVAILABLE, info=info, latest=info.version)
        return CheckResult(UP_TO_DATE, latest=str(latest_tag).lstrip("vV"))
    except UpdateError as exc:
        log.error("Resposta inválida ao checar atualização: %s", exc)
        return CheckResult(ERROR, message=str(exc))
    finally:
        resp.close()


def _from_cached(cached: UpdateInfo | None, current: str, plat: str) -> CheckResult:
    if cached is None:
        return CheckResult(UP_TO_DATE)
    newer, mine = parse_version(cached.version), parse_version(current)
    if newer and mine and newer > mine:
        return CheckResult(AVAILABLE, info=cached, latest=cached.version)
    return CheckResult(UP_TO_DATE, latest=cached.version)


def _int(value: str | None) -> int:
    try:
        return int(value) if value is not None else 0
    except ValueError:
        return 0


# ------------------------------------------------------------------- download
def _expected_sha256(info: UpdateInfo, transport: Transport) -> str:
    if info.sha256 and len(info.sha256) == 64:
        return info.sha256
    if not info.sums_url:
        raise UpdateError("a Release não traz SHA256 para conferir o arquivo; atualização recusada")
    resp = transport(info.sums_url, {})
    try:
        if resp.status != 200:
            raise UpdateError(f"não foi possível baixar o SHA256SUMS (HTTP {resp.status})")
        text = _read_limited(resp, 100_000).decode("utf-8", "replace")
    finally:
        resp.close()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == info.asset_name and len(parts[0]) == 64:
            return parts[0].lower()
    raise UpdateError(f"o SHA256SUMS não lista {info.asset_name}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def download(
    info: UpdateInfo,
    dest: Path,
    transport: Transport = default_transport,
    progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] = lambda: False,
) -> Path:
    """Baixa para ``dest`` (arquivo parcial ``dest.part``), confere tamanho e SHA256 e só então
    renomeia para ``dest``. Em qualquer falha apaga o parcial."""
    if not is_allowed_url(info.url):
        raise UpdateError("endereço de download não permitido")
    expected = _expected_sha256(info, transport)
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    log.info("Baixando %s (%d bytes) para %s", info.url, info.size, dest)
    try:
        resp = transport(info.url, {"Accept": "application/octet-stream"})
    except ConnectionError as exc:
        raise UpdateError(f"falha de rede ao baixar: {exc}") from exc
    h = hashlib.sha256()
    total = 0
    try:
        if resp.status != 200:
            raise UpdateError(f"download falhou (HTTP {resp.status})")
        with part.open("wb") as out:
            while True:
                if should_cancel():
                    raise UpdateError("download cancelado")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES or (info.size and total > info.size):
                    raise UpdateError("o arquivo baixado é maior que o anunciado")
                h.update(chunk)
                out.write(chunk)
                if progress:
                    progress(total, info.size)
        if info.size and total != info.size:
            raise UpdateError(f"tamanho diferente do anunciado ({total} de {info.size} bytes)")
        if h.hexdigest() != expected:
            raise UpdateError("SHA256 do arquivo baixado não confere; atualização recusada")
        os.replace(part, dest)
    except (OSError, ConnectionError) as exc:
        raise UpdateError(f"falha ao baixar: {exc}") from exc
    finally:
        resp.close()
        try:
            part.unlink()
        except OSError:
            pass
    log.info("Download verificado (SHA256 %s…).", h.hexdigest()[:12])
    return dest


# ------------------------------------------------------------------- instalar
@dataclass
class Target:
    """Onde o programa instalado vive e como atualizá-lo."""

    mode: str  # "replace" (troca o arquivo) ou "manual" (abre a página)
    path: Path | None = None
    reason: str = ""


def detect_target(env: dict[str, str] | None = None, frozen: bool | None = None,
                  executable: str | None = None, plat: str | None = None) -> Target:
    env = os.environ if env is None else env
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    plat = plat or platform_key()
    if env.get("FLATPAK_ID"):
        return Target("manual", reason="No Flatpak as atualizações vêm da loja de aplicativos.")
    if plat == "linux":
        appimage = env.get("APPIMAGE")
        if not appimage:
            return Target("manual", reason="Fora do AppImage, atualize pelo mesmo meio da instalação.")
        path = Path(appimage)
    elif plat == "windows":
        if not frozen:
            return Target("manual", reason="Rodando do código-fonte; atualize com git.")
        path = Path(executable or sys.executable)
    else:
        return Target("manual", reason="Sistema sem atualização automática.")
    if not path.exists() or not os.access(path.parent, os.W_OK) or not os.access(path, os.W_OK):
        return Target("manual", path, "Sem permissão para trocar o programa nesta pasta.")
    return Target("replace", path)


def staged_path(target: Path) -> Path:
    """Arquivo novo ao lado do atual (mesmo volume, para a troca ser atômica)."""
    return target.with_name(target.name + ".new")


def old_path(target: Path) -> Path:
    return target.with_name(target.name + ".old")


def install(new_file: Path, target: Path, plat: str | None = None) -> None:
    """Troca ``target`` por ``new_file`` (já verificado). Reverte se algo falhar no meio."""
    plat = plat or platform_key()
    staged = staged_path(target)
    try:
        if new_file != staged:
            shutil.copy2(new_file, staged)
        if plat == "linux":
            os.chmod(staged, 0o755)
            os.replace(staged, target)  # atômico; o processo em execução segue com o inode antigo
        else:
            old = old_path(target)
            try:
                if old.exists():
                    old.unlink()
            except OSError:
                pass
            os.replace(target, old)  # o Windows deixa renomear um .exe em uso
            try:
                os.replace(staged, target)
            except OSError:
                os.replace(old, target)  # volta tudo como estava
                raise
    except OSError as exc:
        raise UpdateError(f"não foi possível instalar a atualização: {exc}") from exc
    finally:
        if new_file != staged and new_file.exists() and new_file.parent == target.parent:
            try:
                new_file.unlink()
            except OSError:
                pass
    log.info("Atualização instalada em %s.", target)


def cleanup_leftovers(target: Path) -> None:
    """No início: apaga o ``.old`` da troca anterior e restos de download interrompido."""
    for p in (old_path(target), target.with_name(target.name + ".new.part")):
        try:
            p.unlink()
            log.info("Removido resto de atualização: %s", p)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("Não foi possível remover %s: %s", p, exc)


def relaunch(target: Path, args: list[str] | None = None) -> None:
    """Abre o programa já atualizado, separado do processo atual."""
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # o novo onefile não herda a pasta temporária deste
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    log.info("Reabrindo %s", target)
    subprocess.Popen([str(target), *(args or [])], env=env, close_fds=True, **kwargs)  # noqa: S603


# --------------------------------------------------------------- pendente
def remember_pending(settings: SettingsStore, info: UpdateInfo, path: Path, sha256: str) -> None:
    settings.update(pending_update={"version": info.version, "path": str(path), "sha256": sha256})


def pending_ready(settings: SettingsStore, current: str = __version__) -> tuple[str, Path] | None:
    """(versão, arquivo) de uma atualização já baixada e ainda íntegra; limpa a anotação se não servir."""
    pend = settings.get("pending_update")
    if not isinstance(pend, dict):
        return None
    version, path, sha = pend.get("version"), pend.get("path"), pend.get("sha256")
    newer, mine = parse_version(version or ""), parse_version(current)
    if not (newer and mine and newer > mine and isinstance(path, str) and isinstance(sha, str)):
        _drop_pending(settings, path)
        return None
    p = Path(path)
    try:
        if not p.is_file() or sha256_of(p) != sha:
            log.warning("Atualização pendente %s não está íntegra; descartada.", p)
            _drop_pending(settings, path)
            return None
    except OSError:
        _drop_pending(settings, path)
        return None
    return str(newer), p


def _drop_pending(settings: SettingsStore, path: object) -> None:
    settings.update(pending_update=None)
    if isinstance(path, str):
        try:
            Path(path).unlink()
        except OSError:
            pass


def apply_pending_on_startup(settings: SettingsStore, target: Target, current: str = __version__,
                             do_relaunch: Callable[[Path], None] = relaunch) -> bool:
    """Se há atualização baixada e verificada, instala e reabre. ``True`` = o processo deve sair."""
    if target.mode != "replace" or target.path is None:
        return False
    cleanup_leftovers(target.path)
    ready = pending_ready(settings, current)
    if ready is None:
        return False
    version, path = ready
    try:
        install(path, target.path)
    except UpdateError as exc:
        log.error("Instalação da atualização pendente falhou: %s", exc)
        return False
    settings.update(pending_update=None)
    do_relaunch(target.path)
    return True
