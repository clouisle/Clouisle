import os
import uvicorn

import main


def test_worker_cli_keeps_general_queue_default(monkeypatch):
    calls = []
    monkeypatch.setattr("sys.argv", ["main.py", "worker"])
    monkeypatch.setattr(main, "start_worker", lambda **kwargs: calls.append(kwargs))

    main.main()

    assert calls == [{"concurrency": 4, "queues": "default,agent,knowledge,workflow"}]


def test_start_server_dev_sets_graceful_shutdown_timeout_and_app_reload_dir(
    monkeypatch,
):
    calls = []
    monkeypatch.setattr(os, "chdir", lambda _path: None)
    monkeypatch.setattr(
        uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs))
    )

    main.start_server(host="127.0.0.1", port=8000, reload=True)

    assert calls == [
        (
            "app.main:app",
            {
                "host": "127.0.0.1",
                "port": 8000,
                "reload": True,
                "reload_dirs": [os.path.join(main.BACKEND_DIR, "app")],
                "timeout_graceful_shutdown": 3,
            },
        )
    ]
