import pytest
import json

from autokey_pixel.config.profile import DEFAULT_PROFILE, Profile, ProfileStore
from autokey_pixel.core import timing


def test_defaults():
    p = Profile()
    assert (p.interval_ms, p.hold_ms, p.interval_jitter_ms, p.hold_jitter_ms) == (100, 50, 15, 10)


def test_normalize_clamps():
    p = Profile(interval_ms=1, hold_ms=99999, interval_jitter_ms=500, hold_jitter_ms=-3,
                distribution="x", send_mode="y").normalized()
    assert p.interval_ms == 10
    assert p.hold_ms == timing.LIMITS["hold_ms"][1]
    assert p.interval_jitter_ms == 5
    assert p.hold_jitter_ms == 0
    assert p.distribution == "uniform"
    assert p.send_mode == "scancode"


def test_store_roundtrip(tmp_path):
    store = ProfileStore(tmp_path)
    assert store.names() == [DEFAULT_PROFILE]
    name = store.save("Jogo: teste/1", Profile(interval_ms=250, key_name="F"))
    assert name == "Jogo_ teste_1"
    assert store.load(name).interval_ms == 250
    assert name in store.names()
    store.set_last_used(name)
    assert store.last_used() == name
    store.delete(name)
    assert store.load(name) == Profile()


def test_load_ignores_unknown_and_bad_files(tmp_path):
    store = ProfileStore(tmp_path)
    store.profiles_dir.mkdir(parents=True)
    (store.profiles_dir / "a.json").write_text(json.dumps({"hold_ms": 70, "extra": 1}))
    (store.profiles_dir / "b.json").write_text("{not json")
    assert store.load("a").hold_ms == 70
    assert store.load("b") == Profile()


BOM = b"\xef\xbb\xbf"


def _write(store, name, raw: bytes):
    store.profiles_dir.mkdir(parents=True, exist_ok=True)
    path = store._path(name)
    path.write_bytes(raw)
    return path


def test_profile_with_utf8_bom_loads(tmp_path):
    """Regressão #3: arquivo salvo pelo PowerShell/Bloco de Notas começa com BOM."""
    store = ProfileStore(tmp_path)
    payload = json.dumps({"interval_ms": 250, "hold_ms": 80, "key_name": "F"}).encode("utf-8")
    _write(store, "Jogo", BOM + payload)
    res = store.load_result("Jogo")
    assert not res.unreadable and not res.warnings
    assert (res.profile.interval_ms, res.profile.hold_ms, res.profile.key_name) == (250, 80, "F")


def test_settings_with_bom_is_read(tmp_path):
    store = ProfileStore(tmp_path)
    store.root.mkdir(parents=True, exist_ok=True)
    store.settings_file.write_bytes(BOM + b'{"last_profile": "Jogo"}')
    assert store.last_used() == "Jogo"


def test_one_bad_field_keeps_the_others_and_warns(tmp_path):
    store = ProfileStore(tmp_path)
    _write(store, "p", json.dumps({"interval_ms": "abc", "hold_ms": 80, "always_on_top": True}).encode())
    res = store.load_result("p")
    assert not res.unreadable
    assert res.profile.hold_ms == 80 and res.profile.always_on_top is True
    assert res.profile.interval_ms == Profile().interval_ms
    assert any("interval_ms" in w for w in res.warnings)


def test_clamped_value_is_reported(tmp_path):
    store = ProfileStore(tmp_path)
    _write(store, "p", json.dumps({"interval_ms": 1}).encode())
    res = store.load_result("p")
    assert res.profile.interval_ms == 10
    assert any("ajustado" in w for w in res.warnings)


def test_missing_file_is_not_a_problem(tmp_path):
    res = ProfileStore(tmp_path).load_result("nada")
    assert not res.exists and not res.problem and res.profile == Profile()


@pytest.mark.parametrize("raw", [b"{not json", b'["lista"]', b"\xff\xfe\x00bad", b"42"])
def test_unreadable_file_is_backed_up_and_untouched(tmp_path, raw):
    store = ProfileStore(tmp_path)
    path = _write(store, "ruim", raw)
    res = store.load_result("ruim")
    assert res.unreadable and res.problem and res.profile == Profile()
    assert path.read_bytes() == raw  # original intocado
    assert res.backup is not None and res.backup.read_bytes() == raw
    # uma segunda leitura não sobrescreve o backup anterior
    res2 = store.load_result("ruim")
    assert res2.backup != res.backup and res2.backup.read_bytes() == raw


def test_save_is_utf8_without_bom_and_leaves_no_temp_files(tmp_path):
    store = ProfileStore(tmp_path)
    store.save("Padrão", Profile(key_name="É"))
    raw = store._path("Padrão").read_bytes()
    assert not raw.startswith(BOM)
    assert json.loads(raw.decode("utf-8"))["key_name"] == "É"
    store.set_last_used("Padrão")
    assert not store.settings_file.read_bytes().startswith(BOM)
    assert not list(tmp_path.rglob("*.tmp"))


def test_non_object_settings_does_not_crash(tmp_path):
    store = ProfileStore(tmp_path)
    store.root.mkdir(parents=True, exist_ok=True)
    store.settings_file.write_text("[1]")
    assert store.last_used() == DEFAULT_PROFILE


def test_windows_reserved_names_are_renamed(tmp_path):
    store = ProfileStore(tmp_path)
    assert store._safe("CON") != "CON"
    assert store._safe("nul.txt").upper() != "NUL.TXT"


# ------------------------------------------------------------------ #4: limites
@pytest.mark.parametrize("field", ["interval_ms", "hold_ms", "repeat_limit"])
def test_every_limit_is_enforced_at_both_ends(field):
    lo, hi = timing.LIMITS[field]
    assert getattr(Profile(**{field: lo - 1}).normalized(), field) == lo
    assert getattr(Profile(**{field: lo}).normalized(), field) == lo
    assert getattr(Profile(**{field: hi}).normalized(), field) == hi
    assert getattr(Profile(**{field: hi + 1}).normalized(), field) == hi


def test_jitter_at_the_ceiling_is_kept_and_above_is_cut():
    p = Profile(interval_ms=100, hold_ms=40, interval_jitter_ms=50, hold_jitter_ms=20).normalized()
    assert (p.interval_jitter_ms, p.hold_jitter_ms) == (50, 20)
    p = Profile(interval_ms=100, hold_ms=40, interval_jitter_ms=51, hold_jitter_ms=21).normalized()
    assert (p.interval_jitter_ms, p.hold_jitter_ms) == (50, 20)


def test_old_profile_below_new_minimum_is_adjusted_with_a_warning(tmp_path):
    """Perfis da v0.1 aceitavam pressionada de 1 ms: carrega ajustando e avisando."""
    store = ProfileStore(tmp_path)
    store.profiles_dir.mkdir(parents=True)
    store._path("antigo").write_text(json.dumps({"hold_ms": 1, "hold_jitter_ms": 0, "interval_ms": 500}))
    res = store.load_result("antigo")
    assert res.profile.hold_ms == timing.LIMITS["hold_ms"][0]
    assert res.profile.interval_ms == 500
    assert any("hold_ms" in w and "ajustado" in w for w in res.warnings)


def test_long_interval_now_allowed():
    assert Profile(interval_ms=45 * 60_000).normalized().interval_ms == 45 * 60_000
