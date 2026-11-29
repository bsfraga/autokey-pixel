import logging
import sys
import threading

import pytest

from autokey_pixel.core import logging_setup as ls
from autokey_pixel.core.repeater import Repeater, RepeatSettings


@pytest.fixture
def logfile(tmp_path):
    path = ls.setup_logging(level="DEBUG", root=tmp_path)
    yield path
    ls.shutdown_logging()


def _flush():
    ls._state["handler"].flush()


def test_writes_to_rotating_file_and_is_idempotent(tmp_path):
    ls.setup_logging(level="INFO", root=tmp_path)
    ls.setup_logging(level="INFO", root=tmp_path)  # reconfigurar não duplica handler
    logging.getLogger("autokey_pixel.teste").info("olá log")
    _flush()
    text = (tmp_path / "logs" / ls.LOG_FILE).read_text(encoding="utf-8")
    assert text.count("olá log") == 1
    assert len(logging.getLogger("autokey_pixel").handlers) == 1
    ls.shutdown_logging()


def test_rotation_keeps_bounded_files(tmp_path):
    ls.setup_logging(level="INFO", root=tmp_path, max_bytes=2000, backups=2)
    lg = logging.getLogger("autokey_pixel.rot")
    for i in range(500):
        lg.info("linha %d %s", i, "x" * 50)
    _flush()
    files = sorted(p.name for p in (tmp_path / "logs").glob("autokey-pixel.log*"))
    assert files == ["autokey-pixel.log", "autokey-pixel.log.1", "autokey-pixel.log.2"]
    ls.shutdown_logging()


def test_level_priority(tmp_path, monkeypatch):
    monkeypatch.delenv(ls.ENV_LEVEL, raising=False)
    assert ls.resolve_level(root=tmp_path) == logging.INFO
    ls.write_debug_flag(True, tmp_path)
    assert ls.resolve_level(root=tmp_path) == logging.DEBUG
    monkeypatch.setenv(ls.ENV_LEVEL, "WARNING")
    assert ls.resolve_level(root=tmp_path) == logging.WARNING
    assert ls.resolve_level("ERROR", tmp_path) == logging.ERROR
    monkeypatch.setenv(ls.ENV_LEVEL, "lixo")
    assert ls.resolve_level(root=tmp_path) == logging.DEBUG  # valor inválido é ignorado


@pytest.fixture
def hooks(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(sys, "unraisablehook", sys.unraisablehook)
    ls._state["hooks"] = False
    ls.install_exception_hooks(tmp_path)
    yield
    ls._state["hooks"] = False
    import faulthandler

    faulthandler.disable()
    if ls._state["fault_file"]:
        ls._state["fault_file"].close()
        ls._state["fault_file"] = None


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_uncaught_exceptions_reach_the_log(logfile, hooks):
    try:
        raise RuntimeError("boom-principal")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())

    def worker():
        raise ValueError("boom-thread")

    t = threading.Thread(target=worker, name="trabalhadora")
    t.start()
    t.join()
    _flush()
    text = logfile.read_text(encoding="utf-8")
    assert "boom-principal" in text and "Traceback" in text
    assert "boom-thread" in text and "trabalhadora" in text


def test_repeater_logs_error_and_timing_summary(logfile):
    done = threading.Event()

    def boom(*a):
        raise OSError("bloqueado-xyz")

    Repeater(boom, on_stopped=lambda n, e: done.set()).start(
        RepeatSettings(0x45, True, 1, 1, 0, 0, "uniform", 3))
    assert done.wait(5)
    _flush()
    assert "bloqueado-xyz" in logfile.read_text(encoding="utf-8")


def test_repeater_measures_timing(logfile):
    done = threading.Event()
    r = Repeater(lambda *a: None, on_stopped=lambda n, e: done.set())
    r.start(RepeatSettings(0x45, True, 2, 2, 0, 0, "uniform", 5))
    assert done.wait(5)
    _flush()
    assert len(r.last_stats.hold_err) == 5
    text = logfile.read_text(encoding="utf-8")
    assert "Repetição terminou: 5 ciclo(s)" in text and "ciclo 4:" in text  # DEBUG ligado


def test_system_info_has_the_essentials(tmp_path):
    info = ls.system_info(tmp_path)
    for key in ("app_version", "python", "sistema", "pasta_de_configuracao", "pasta_de_logs"):
        assert info[key]
