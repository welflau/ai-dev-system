"""客户端提交的一批设置必须全部生效，或保留原来的值。"""
import sqlite3

import pytest

from api import system_settings as api
from database import Database


@pytest.mark.asyncio
async def test_last_setting_failure_does_not_replace_first_value(monkeypatch):
    store = Database(":memory:")
    await store.connect()
    try:
        await store.init_tables()
        monkeypatch.setattr(api, "db", store)
        assert await api.get_setting("projects_default_dir") == api._DEFAULTS["projects_default_dir"]
        assert await api.get_setting("unknown") == ""
        await api.update_settings(api.SettingsUpdate(settings={"projects_default_dir": "previous", "unrelated": "keep"}))
        await store.execute("CREATE TRIGGER bad_setting BEFORE INSERT ON system_settings WHEN NEW.key='busy' "
                            "BEGIN SELECT RAISE(ABORT,'busy'); END")
        with pytest.raises(sqlite3.IntegrityError, match="busy"):
            await api.update_settings(api.SettingsUpdate(settings={"projects_default_dir": "new", "busy": "x"}))
        assert (await api.read_setting("projects_default_dir"))["value"] == "previous"
        assert (await api.read_all_settings())["settings"]["unrelated"] == "keep"
    finally:
        await store.disconnect()
