"""scripts/smoke_test.py runs against a real server, so it is known to work before it is
pointed at the public URL."""

import importlib.util
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
import uvicorn
from fastapi import FastAPI

SCRIPT = Path(__file__).parent.parent / "scripts" / "smoke_test.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("smoke_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def base_url(app: FastAPI) -> Iterator[str]:
    """The test app (with its own database) served by uvicorn on a free local port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "the server did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def test_smoke_script_passes_on_a_working_app(base_url: str) -> None:
    lines: list[str] = []

    load_script().run(base_url, log=lines.append)

    assert lines[-1] == "- logged out"
    assert any("found in My searches" in line for line in lines)


def test_smoke_script_fails_when_a_step_breaks(app: FastAPI, base_url: str) -> None:
    from app.routers.searches import get_search_limiter

    smoke = load_script()

    class Refuses:
        def hit(self, key: str) -> float:
            return 60.0

    app.dependency_overrides[get_search_limiter] = lambda: Refuses()

    with pytest.raises(smoke.SmokeTestFailed, match="POST /api/searches: expected 201, got 429"):
        smoke.run(base_url, log=lambda _line: None)


def test_main_reports_an_unreachable_url(capsys: pytest.CaptureFixture[str],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    smoke = load_script()
    monkeypatch.setattr("sys.argv", ["smoke_test.py", "http://127.0.0.1:9"])

    assert smoke.main() == 1
    assert "FAILED: cannot reach" in capsys.readouterr().out
