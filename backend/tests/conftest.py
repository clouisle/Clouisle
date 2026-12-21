"""Suite-wide guards that keep unit tests off real infrastructure.

The suite runs without a Redis server or a Celery worker, both locally and in
CI, so code paths that reach for them exercise the "infrastructure is down"
branches. With production retry policies in place those branches dominated the
suite runtime: roughly 19s per Celery publish (result-backend retries) and 4s
per Redis command (redis-py retries with backoff) before the call finally
failed. The guards below keep the outcome of each call identical - the
operation still fails immediately - and only remove the waiting.

Tests that assert on infrastructure calls patch the call site themselves, which
takes precedence over these defaults.
"""

import atexit
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import redis.asyncio as aioredis
from kombu.exceptions import OperationalError
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.celery import celery_app

# tiktoken downloads its BPE files on first use. Left to its default it caches
# them under the process temp dir, which pytest workers get a fresh copy of, so
# every run re-downloaded them (measured: 12s for one token-counting test).
# Pin a stable cache location; an explicit TIKTOKEN_CACHE_DIR still wins.
os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(Path.home() / ".cache" / "tiktoken"))

_redis_init = aioredis.Redis.__init__
_orig_subprocess_run = subprocess.run
_template_venv_root: Path | None = None
_template_venv_python: str | None = None


def _get_template_venv(python_binary: str) -> Path:
    """Create one reusable Python venv per pytest worker process."""
    global _template_venv_root, _template_venv_python
    if (
        _template_venv_root is not None
        and _template_venv_root.exists()
        and _template_venv_python == python_binary
    ):
        return _template_venv_root

    tmp_dir = Path(tempfile.mkdtemp(prefix="clouisle-test-venv-"))
    atexit.register(shutil.rmtree, tmp_dir, True)
    venv_dir = tmp_dir / "venv"
    _orig_subprocess_run(
        [python_binary, "-m", "venv", str(venv_dir)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _template_venv_root = venv_dir
    _template_venv_python = python_binary
    return venv_dir


def _clone_template_venv(python_binary: str, target_dir: Path) -> None:
    """Copy the cached template venv into ``target_dir`` and fix script paths."""
    template = _get_template_venv(python_binary)
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    shutil.copytree(template, target_dir, symlinks=True)

    old_prefix = str(template).encode("utf-8")
    new_prefix = str(target_dir).encode("utf-8")
    bin_dir = target_dir / "bin"
    if bin_dir.is_dir():
        for entry in bin_dir.iterdir():
            if entry.is_symlink() or not entry.is_file():
                continue
            try:
                content = entry.read_bytes()
            except OSError:
                continue
            if old_prefix in content:
                entry.write_bytes(content.replace(old_prefix, new_prefix))


def _fast_subprocess_run(command, *args, **kwargs):
    """Clone a per-worker template venv instead of running ``-m venv`` per test.

    If a test patches ``subprocess.run`` itself, that monkeypatch replaces this
    wrapper and executes directly, so tests asserting on ``subprocess.run``
    arguments remain untouched.
    """
    if (
        isinstance(command, (list, tuple))
        and len(command) == 4
        and command[1:3] == ["-m", "venv"]
        and isinstance(command[0], str)
        and isinstance(command[3], (str, Path))
    ):
        _clone_template_venv(command[0], Path(command[3]))
        return subprocess.CompletedProcess(command, 0)
    return _orig_subprocess_run(command, *args, **kwargs)


def _redis_init_without_retries(self, *args, **kwargs):
    """Build Redis clients that give up on the first connection failure.

    Unreachable Redis is the normal test condition, so retrying it only costs
    wall-clock time; callers already handle the raised error.
    """
    kwargs.setdefault("retry", Retry(NoBackoff(), 0))
    kwargs.setdefault("socket_connect_timeout", 0.05)
    kwargs.setdefault("socket_timeout", 0.05)
    _redis_init(self, *args, **kwargs)


def _send_task_without_broker(*args, **kwargs):
    """Fail publishes the way an unreachable broker does, but immediately."""
    raise OperationalError(
        "The test suite has no Celery broker; patch celery_app.send_task to "
        "assert that a task was published."
    )


@pytest.fixture(scope="session", autouse=True)
def _fail_fast_infrastructure():
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(aioredis.Redis, "__init__", _redis_init_without_retries)
    monkeypatch.setattr(celery_app, "send_task", _send_task_without_broker)
    monkeypatch.setattr(subprocess, "run", _fast_subprocess_run)
    yield
    monkeypatch.undo()
