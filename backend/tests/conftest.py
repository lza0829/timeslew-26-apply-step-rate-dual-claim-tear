from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 在导入 app 之前指到系统临时目录，避免在仓库里留下测试库。
os.environ.setdefault("TIMESLEW_DB", str(Path(tempfile.gettempdir()) / "timeslew-pytest.db"))

import pytest  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import app.db as dbmod
    from app.seed import seed_if_empty
    from app.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "timeslew.db")
    with dbmod.db() as conn:
        dbmod.init_schema(conn)
    seed_if_empty()
    return TestClient(app)
