import os, sys, shutil, tempfile
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Keep panel tests on one worker unless a test overrides the env.
os.environ.setdefault("KROPPY_WORKERS", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DATA = os.path.join(os.path.dirname(__file__), "data")


@pytest.fixture(scope="session")
def qapp():
    from krop.qt import QApplication
    app = QApplication.instance() or QApplication(["krop-test"])
    app.setOrganizationName("krop-test")
    app.setApplicationName("krop-test")
    yield app


@pytest.fixture
def scan(tmp_path):
    p = tmp_path / "scanlike.pdf"
    shutil.copy(os.path.join(DATA, "scanlike.pdf"), p)
    return str(p)


def cli_env(tmp_path, **extra):
    """Environment for a kroppy subprocess that cannot touch user settings.

    XDG_CONFIG_HOME is enough on Linux. On macOS, Qt's native QSettings
    backend ignores that variable and HOME, so application.py switches
    to an ini file under XDG_CONFIG_HOME when the variable is set.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = tmp_path / "config"
    os.makedirs(cfg, exist_ok=True)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root,
               XDG_CONFIG_HOME=str(cfg))
    env.update(extra)
    return env


# QLocalServer on macOS fails with "Name error" when the socket path
# is longer than sockaddr_un.sun_path (104 bytes, including the NUL).
# pytest's tmp_path under /var/folders often exceeds that, so control
# tests listen in a short directory under /tmp.
def control_sock(runtime):
    return os.path.join(runtime, "kroppy-%d.sock" % os.getpid())


@pytest.fixture
def short_runtime(monkeypatch):
    path = tempfile.mkdtemp(prefix="kp", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", path)
    # Keep discover_sockets() from also scanning a long or shared temp dir.
    monkeypatch.setattr(tempfile, "gettempdir", lambda: path)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def new_window(log):
    from krop.activitylog import install, patch_classes
    patch_classes(log)
    from krop.mainwindow import MainWindow
    w = MainWindow()
    install(w, log)
    w.logPath = log
    return w


@pytest.fixture
def window(qapp, tmp_path):
    """A krop MainWindow with the activity log going to tmp_path/activity.log."""
    w = new_window(str(tmp_path / "activity.log"))
    yield w
    w.close()
    qapp.processEvents()


@pytest.fixture(autouse=True)
def cleanup_defaults_off():
    """Keep fill/edge cleanup off in tests unless a test turns it on.

    Production defaults match pdf-fill-solid.py (fill and edges on).
    """
    try:
        from krop.cleanup import CleanupSettings, set_active
        set_active(CleanupSettings(despeckle=False, fill=False, edges=False))
        yield
        set_active(None)
    except Exception:
        yield


def wait_color_scan(win, qapp, timeout=30.0):
    """Process events until the background color (flatten) scan has finished."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if getattr(win, "_toblack_scan_state", "done") != "running":
            qapp.processEvents()
            return True
        time.sleep(0.01)
    raise AssertionError("color scan did not finish")
