import sys
from pathlib import Path

import pytest
import pytest_asyncio

V3_DIR = Path(__file__).resolve().parent.parent
if str(V3_DIR) not in sys.path:
    sys.path.insert(0, str(V3_DIR))

from config import settings
from database import init_db
from services.currency import _RATE_CACHE
from services.web_auth import login_rate_limiter


@pytest_asyncio.fixture(autouse=True)
async def isolated_sqlite_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_finanzas.db"
    monkeypatch.setattr(settings, "db_path", db_file)
    monkeypatch.setattr(settings, "telegram_allowed_chat_id", None)
    login_rate_limiter.clear()
    _RATE_CACHE.clear()
    await init_db()
    yield db_file
