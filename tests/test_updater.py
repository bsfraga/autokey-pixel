"""Auto-update (#10): HTTP simulado, sem rede."""

import hashlib
import io
import json
import os

import pytest

from autokey_pixel.config.settings import SettingsStore
from autokey_pixel.core import updater as up

PAYLOAD = b"MZ-novo-executavel" * 1000
SHA = hashlib.sha256(PAYLOAD).hexdigest()
ASSET = "AutoKeyPixel.exe"
URL = f"https://github.com/bsfraga/autokey-pixel/releases/download/v0.2.0/{ASSET}"
SUMS_URL = "https://github.com/bsfraga/autokey-pixel/releases/download/v0.2.0/SHA256SUMS"


class FakeResp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status, self.headers, self._io = status, {k.lower(): v for k, v in (headers or {}).items()}, io.BytesIO(body)
        self.closed = False

    def read(self, n=-1):
        return self._io.read(n)

    def close(self):
        self.closed = True


class FakeNet:
    """Registra cada chamada; ``routes`` mapeia URL -> resposta (ou exceção)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        r = self.routes[url]
        if isinstance(r, Exception):
            raise r
        return r() if callable(r) else r


def release_json(tag="v0.2.0", digest=f"sha256:{SHA}", assets=None, **extra):
    base = [
        {"name": ASSET, "size": len(PAYLOAD), "browser_download_url": URL, "digest": digest},
        {"name": "SHA256SUMS", "size": 100, "browser_download_url": SUMS_URL, "digest": None},
        {"name": "AutoKeyPixel-linux-x86_64.AppImage", "size": len(PAYLOAD),
         "browser_download_url": URL.replace(ASSET, "AutoKeyPixel-linux-x86_64.AppImage"), "digest": f"sha256:{SHA}"},
    ]
    return {"tag_name": tag, "html_url": "https://github.com/bsfraga/autokey-pixel/releases/tag/" + tag,
            "assets": assets if assets is not None else base, **extra}


def api(data, status=200, headers=None):
    return lambda: FakeResp(status, json.dumps(data).encode(), headers)


@pytest.fixture
def settings(tmp_path):
    return SettingsStore(tmp_path)


def run_check(settings, net, current="0.1.0", **kw):
    return up.check(settings, current, net, now=kw.pop("now", lambda: 1_000_000.0), plat="windows", **kw)


# --------------------------------------------------------------- versões
@pytest.mark.parametrize("tag,current,status", [
    ("v0.2.0", "0.1.0", up.AVAILABLE),
    ("v0.1.1", "0.1.0", up.AVAILABLE),
    ("v0.1.0", "0.1.0", up.UP_TO_DATE),
    ("v0.0.9", "0.1.0", up.UP_TO_DATE),
    ("v0.10.0", "0.9.0", up.AVAILABLE),  # comparação numérica, não de texto
    ("v1.0.0", "1.0.0rc1", up.AVAILABLE),
])
def test_version_comparison(settings, tag, current, status):
    res = run_check(settings, FakeNet({up.API_URL: api(release_json(tag))}), current)
    assert res.status == status
    if status == up.AVAILABLE:
        assert res.info.version == tag.lstrip("v") and res.info.sha256 == SHA


def test_invalid_tag_is_an_error_not_a_crash(settings):
    res = run_check(settings, FakeNet({up.API_URL: api(release_json("nightly"))}))
    assert res.status == up.ERROR


def test_release_without_the_platform_asset_is_ignored(settings):
    data = release_json(assets=[{"name": "outro.txt", "browser_download_url": URL}])
    assert run_check(settings, FakeNet({up.API_URL: api(data)})).status == up.UP_TO_DATE


def test_garbage_response_is_an_error(settings):
    net = FakeNet({up.API_URL: lambda: FakeResp(200, b"<html>")})
    assert run_check(settings, net).status == up.ERROR
    net = FakeNet({up.API_URL: api(["lista"])})
    assert run_check(settings, net).status == up.ERROR


def test_api_server_error_is_reported(settings):
    assert run_check(settings, FakeNet({up.API_URL: lambda: FakeResp(500)})).status == up.ERROR


# ----------------------------------------------------- quando consultar
def test_disabled_makes_no_network_call_at_all(settings):
    settings.update(auto_update=False)
    net = FakeNet({})
    assert run_check(settings, net).status == up.DISABLED
    assert net.calls == []


def test_check_runs_at_most_every_24h(settings):
    net = FakeNet({up.API_URL: api(release_json("v0.1.0"))})
    run_check(settings, net, now=lambda: 1_000_000.0)
    assert run_check(settings, net, now=lambda: 1_000_000.0 + 3600).status == up.TOO_SOON
    assert len(net.calls) == 1
    assert run_check(settings, net, now=lambda: 1_000_000.0 + 25 * 3600).status == up.UP_TO_DATE
    assert len(net.calls) == 2


def test_force_ignores_interval_and_the_off_switch(settings):
    settings.update(auto_update=False, last_check=1_000_000.0)
    net = FakeNet({up.API_URL: api(release_json("v0.2.0"))})
    assert run_check(settings, net, force=True).status == up.AVAILABLE


def test_offline_is_quiet(settings):
    net = FakeNet({up.API_URL: ConnectionError("sem rede")})
    res = run_check(settings, net)
    assert res.status == up.OFFLINE
    assert settings.get_float("last_check") == 0  # tenta de novo na próxima abertura


@pytest.mark.parametrize("code", [403, 429])
def test_rate_limit_backs_off_until_reset_and_does_not_insist(settings, code):
    reset = 1_000_000 + 1800
    net = FakeNet({up.API_URL: lambda: FakeResp(code, b"{}", {"x-ratelimit-reset": str(reset), "x-ratelimit-remaining": "0"})})
    assert run_check(settings, net).status == up.RATE_LIMITED
    assert settings.get_float("next_check") == reset
    # nova tentativa antes do reset, até com "Verificar agora": nenhuma chamada
    assert run_check(settings, net, now=lambda: 1_000_100.0, force=True).status == up.RATE_LIMITED
    assert len(net.calls) == 1
    # depois do reset volta a consultar
    net.routes[up.API_URL] = api(release_json("v0.1.0"))
    assert run_check(settings, net, now=lambda: float(reset + 1), force=True).status == up.UP_TO_DATE


def test_etag_roundtrip_with_304(settings):
    net = FakeNet({up.API_URL: api(release_json("v0.2.0"), headers={"etag": '"abc"'})})
    assert run_check(settings, net).status == up.AVAILABLE
    net.routes[up.API_URL] = lambda: FakeResp(304)
    res = run_check(settings, net, now=lambda: 1_000_000.0 + 30 * 3600)
    assert res.status == up.AVAILABLE and res.info.version == "0.2.0"
    assert net.calls[-1][1]["If-None-Match"] == '"abc"'


def test_request_carries_no_token_or_identity(settings):
    net = FakeNet({up.API_URL: api(release_json("v0.1.0"))})
    run_check(settings, net)
    _, headers = net.calls[0]
    assert "Authorization" not in headers and "Cookie" not in headers


# ---------------------------------------------------------------- hosts
@pytest.mark.parametrize("url,ok", [
    ("https://github.com/x/y", True),
    ("https://objects.githubusercontent.com/a", True),
    ("https://release-assets.githubusercontent.com/a", True),
    ("http://github.com/x", False),
    ("https://evil.example.com/x", False),
    ("https://github.com.evil.com/x", False),
    ("https://user:pw@github.com/x", False),
    ("https://github.com:8443/x", False),
    ("file:///etc/passwd", False),
])
def test_allowed_urls(url, ok):
    assert up.is_allowed_url(url) is ok


def test_release_with_foreign_download_host_is_refused(settings):
    data = release_json()
    data["assets"][0]["browser_download_url"] = "https://evil.example.com/AutoKeyPixel.exe"
    assert run_check(settings, FakeNet({up.API_URL: api(data)})).status == up.ERROR


# -------------------------------------------------------------- download
def info_for(**kw):
    base = dict(version="0.2.0", tag="v0.2.0", asset_name=ASSET, url=URL, size=len(PAYLOAD),
                sha256=SHA, sums_url=SUMS_URL, page_url=up.RELEASES_PAGE)
    base.update(kw)
    return up.UpdateInfo(**base)


def test_download_verifies_and_renames(tmp_path):
    net = FakeNet({URL: FakeResp(200, PAYLOAD)})
    dest = tmp_path / "AutoKeyPixel.exe.new"
    assert up.download(info_for(), dest, net) == dest
    assert dest.read_bytes() == PAYLOAD and not list(tmp_path.glob("*.part"))


def test_wrong_digest_is_rejected_and_leaves_nothing(tmp_path):
    net = FakeNet({URL: FakeResp(200, PAYLOAD + b"x")})
    with pytest.raises(up.UpdateError):
        up.download(info_for(size=0), tmp_path / "n", net)
    bad = hashlib.sha256(b"outro").hexdigest()
    net = FakeNet({URL: FakeResp(200, PAYLOAD)})
    with pytest.raises(up.UpdateError, match="SHA256"):
        up.download(info_for(sha256=bad), tmp_path / "n", net)
    assert list(tmp_path.iterdir()) == []


def test_size_mismatch_is_rejected(tmp_path):
    net = FakeNet({URL: FakeResp(200, PAYLOAD[:-5])})
    with pytest.raises(up.UpdateError, match="tamanho"):
        up.download(info_for(), tmp_path / "n", net)
    net = FakeNet({URL: FakeResp(200, PAYLOAD * 2)})
    with pytest.raises(up.UpdateError, match="maior"):
        up.download(info_for(), tmp_path / "n", net)


def test_digest_missing_falls_back_to_sha256sums(tmp_path):
    sums = f"{SHA}  {ASSET}\n{'0' * 64}  outro\n".encode()
    net = FakeNet({URL: FakeResp(200, PAYLOAD), SUMS_URL: FakeResp(200, sums)})
    assert up.download(info_for(sha256=None), tmp_path / "n", net).read_bytes() == PAYLOAD


def test_no_digest_and_no_sums_refuses(tmp_path):
    with pytest.raises(up.UpdateError, match="SHA256"):
        up.download(info_for(sha256=None, sums_url=None), tmp_path / "n", FakeNet({}))
    net = FakeNet({SUMS_URL: FakeResp(200, f"{SHA}  outro.exe\n".encode())})
    with pytest.raises(up.UpdateError, match="não lista"):
        up.download(info_for(sha256=None), tmp_path / "n", net)


def test_http_error_and_network_error_on_download(tmp_path):
    with pytest.raises(up.UpdateError, match="404"):
        up.download(info_for(), tmp_path / "n", FakeNet({URL: FakeResp(404)}))
    with pytest.raises(up.UpdateError, match="rede"):
        up.download(info_for(), tmp_path / "n", FakeNet({URL: ConnectionError("caiu")}))


def test_download_refuses_disallowed_host(tmp_path):
    with pytest.raises(up.UpdateError, match="não permitido"):
        up.download(info_for(url="https://evil.example.com/a"), tmp_path / "n", FakeNet({}))


def test_download_can_be_cancelled(tmp_path):
    net = FakeNet({URL: FakeResp(200, PAYLOAD)})
    with pytest.raises(up.UpdateError, match="cancelado"):
        up.download(info_for(), tmp_path / "n", net, should_cancel=lambda: True)
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------- instalar
def _app(tmp_path, name=ASSET, content=b"antigo"):
    app = tmp_path / name
    app.write_bytes(content)
    return app


def test_install_windows_renames_old_and_puts_new(tmp_path):
    app = _app(tmp_path)
    staged = up.staged_path(app)
    staged.write_bytes(PAYLOAD)
    up.install(staged, app, plat="windows")
    assert app.read_bytes() == PAYLOAD
    assert up.old_path(app).read_bytes() == b"antigo"
    up.cleanup_leftovers(app)  # próxima abertura
    assert not up.old_path(app).exists()


def test_install_windows_rolls_back_when_the_swap_fails(tmp_path, monkeypatch):
    app = _app(tmp_path)
    staged = up.staged_path(app)
    staged.write_bytes(PAYLOAD)
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append((str(src), str(dst)))
        if str(dst) == str(app) and str(src) == str(staged):
            raise PermissionError("antivírus segurou o arquivo")
        return real(src, dst)

    monkeypatch.setattr(up.os, "replace", flaky)
    with pytest.raises(up.UpdateError):
        up.install(staged, app, plat="windows")
    assert app.read_bytes() == b"antigo"  # voltou ao que era


def test_install_linux_replaces_atomically_and_keeps_it_executable(tmp_path):
    app = _app(tmp_path, "AutoKeyPixel-linux-x86_64.AppImage")
    staged = up.staged_path(app)
    staged.write_bytes(PAYLOAD)
    up.install(staged, app, plat="linux")
    assert app.read_bytes() == PAYLOAD and os.access(app, os.X_OK)
    assert not staged.exists()


def test_detect_target_modes(tmp_path):
    app = _app(tmp_path)
    assert up.detect_target({}, frozen=True, executable=str(app), plat="windows").mode == "replace"
    assert up.detect_target({}, frozen=False, executable=str(app), plat="windows").mode == "manual"
    assert up.detect_target({"FLATPAK_ID": "x"}, frozen=True, executable=str(app), plat="windows").mode == "manual"
    assert up.detect_target({}, plat="linux").mode == "manual"  # fora do AppImage
    assert up.detect_target({"APPIMAGE": str(app)}, plat="linux").mode == "replace"
    assert up.detect_target({"APPIMAGE": str(tmp_path / "nao-existe")}, plat="linux").mode == "manual"


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root ignora permissões")
def test_detect_target_read_only_folder(tmp_path):
    folder = tmp_path / "ro"
    folder.mkdir()
    app = _app(folder)
    folder.chmod(0o555)
    try:
        t = up.detect_target({}, frozen=True, executable=str(app), plat="windows")
        assert t.mode == "manual" and "permissão" in t.reason
    finally:
        folder.chmod(0o755)


# --------------------------------------------------------------- pendente
def test_pending_update_is_applied_on_next_start(tmp_path, settings):
    app = _app(tmp_path)
    staged = up.staged_path(app)
    staged.write_bytes(PAYLOAD)
    up.remember_pending(settings, info_for(), staged, SHA)
    relaunched = []
    target = up.Target("replace", app)
    assert up.apply_pending_on_startup(settings, target, "0.1.0", relaunched.append) is True
    assert app.read_bytes() == PAYLOAD and relaunched == [app]
    assert settings.get("pending_update") is None


def test_pending_with_corrupted_file_is_discarded(tmp_path, settings):
    app = _app(tmp_path)
    staged = up.staged_path(app)
    staged.write_bytes(b"adulterado")
    up.remember_pending(settings, info_for(), staged, SHA)
    assert up.apply_pending_on_startup(settings, up.Target("replace", app), "0.1.0", lambda p: None) is False
    assert app.read_bytes() == b"antigo" and not staged.exists()


def test_pending_already_installed_version_is_dropped(tmp_path, settings):
    app = _app(tmp_path)
    staged = up.staged_path(app)
    staged.write_bytes(PAYLOAD)
    up.remember_pending(settings, info_for(), staged, SHA)
    assert up.apply_pending_on_startup(settings, up.Target("replace", app), "0.2.0", lambda p: None) is False
    assert settings.get("pending_update") is None


def test_manual_target_never_installs(tmp_path, settings):
    assert up.apply_pending_on_startup(settings, up.Target("manual"), "0.1.0", lambda p: None) is False


# -------------------------------------------------------------- settings
def test_settings_keep_unknown_keys_and_last_profile(tmp_path):
    from autokey_pixel.config.profile import ProfileStore

    store = SettingsStore(tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({"futuro": [1, 2]}))
    ProfileStore(tmp_path).set_last_used("Jogo")
    store.update(auto_update=False)
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data == {"futuro": [1, 2], "last_profile": "Jogo", "auto_update": False}
    assert ProfileStore(tmp_path).last_used() == "Jogo"


def test_settings_defaults_and_bad_values(tmp_path):
    store = SettingsStore(tmp_path)
    assert store.get_bool("auto_update") is True  # padrão: ligado
    (tmp_path / "settings.json").write_text(json.dumps({"auto_update": "talvez", "last_check": "ontem"}))
    assert store.get_bool("auto_update") is True and store.get_float("last_check") == 0.0
    (tmp_path / "settings.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"auto_update": False}).encode())
    assert store.get_bool("auto_update") is False  # BOM ok


def test_no_update_flag_and_startup_failure_never_blocks(monkeypatch):
    from autokey_pixel import main as m

    assert m.parse_args(["--no-update"]).no_update is True
    assert m.parse_args([]).no_update is False

    def boom(*a, **k):
        raise RuntimeError("quebrou")

    monkeypatch.setattr(up, "apply_pending_on_startup", boom)
    assert m._apply_pending_update() is False  # só registra; o programa abre


# ------------------------------------------------ certificado (achado no Windows limpo)
def test_certificate_failure_is_reported_as_such_not_as_offline(settings):
    net = FakeNet({up.API_URL: up.TlsError("certificado")})
    res = run_check(settings, net)
    assert res.status == up.ERROR and "certificado" in res.message.lower()
    assert settings.get_float("last_check") == 0


def test_default_transport_retries_with_certifi_when_system_store_fails(monkeypatch):
    import ssl
    import urllib.error

    attempts = []

    class FakeOpener:
        def __init__(self, ctx):
            self.ctx = ctx

        def open(self, req, timeout=None):
            attempts.append(self.ctx)
            if len(attempts) == 1:
                raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate"))
            raise urllib.error.HTTPError(req.full_url, 304, "nm", {}, None)

    monkeypatch.setattr(up, "_ssl_contexts", lambda: ["sistema", "certifi"])
    monkeypatch.setattr(up.urllib.request, "HTTPSHandler", lambda context: context)
    monkeypatch.setattr(up.urllib.request, "build_opener", lambda *h: FakeOpener(h[-1]))
    resp = up.default_transport(up.API_URL, {})
    assert resp.status == 304 and attempts == ["sistema", "certifi"]


def test_default_transport_gives_tls_error_when_both_fail(monkeypatch):
    import ssl
    import urllib.error

    class Bad:
        def open(self, req, timeout=None):
            raise urllib.error.URLError(ssl.SSLCertVerificationError("falhou"))

    monkeypatch.setattr(up, "_ssl_contexts", lambda: [1, 2])
    monkeypatch.setattr(up.urllib.request, "HTTPSHandler", lambda context: context)
    monkeypatch.setattr(up.urllib.request, "build_opener", lambda *h: Bad())
    with pytest.raises(up.TlsError):
        up.default_transport(up.API_URL, {})
