"""恢复会话与附件读取：项目之间的同名会话独立，文件读写均在临时目录。"""
import base64
import json
from io import BytesIO
from unittest.mock import AsyncMock

from fastapi import HTTPException, UploadFile
import pytest

import config
from api import chat
from database import Database


@pytest.mark.asyncio
async def test_shared_session_id_uses_only_its_owner_poison_flag(monkeypatch,tmp_path):
    db=Database(":memory:")
    await db.connect()
    try:
        await db.init_tables()
        for pid in ("p","q"):
            await db.insert("projects",dict(id=pid,name=pid,created_at="now",updated_at="now"))
        monkeypatch.setattr(chat,"db",db)
        monkeypatch.setattr(config,"BASE_DIR",tmp_path)
        await db.insert("chat_sessions",dict(id="legacy",project_id="q",title="q",created_at="now",updated_at="now",last_status="poisoned"))
        urls=await chat._save_images("p",["data:image/png;base64,"+base64.b64encode(b"image").decode()])
        for mid, pid, date, images in (("first","p","1",None),("last","p","2",json.dumps(urls)),("unrelated","q","3",None)):
            await db.insert("chat_messages",dict(id=mid,project_id=pid,role="user",content=mid,created_at=date,session_id="legacy",images_json=images))
        assert await chat._load_session_history("legacy","q")==[]
        row, = await chat._load_session_history("legacy","p",limit=1)
        assert row["content"][0]["source"]=={"type":"base64","media_type":"image/png","data":base64.b64encode(b"image").decode()}
        assert row["content"][-1]=={"type":"text","text":"last"}
        assert chat._history_images_to_blocks('{"bad":"shape"}')==[]
    finally:
        await db.disconnect()


@pytest.mark.asyncio
async def test_attachment_reads_only_limit_plus_one_and_returns_expected_shapes():
    limit=10*1024*1024
    large=UploadFile(filename="notes.md",file=BytesIO())
    large.read=AsyncMock(return_value=b"x"*(limit+1))
    with pytest.raises(HTTPException) as error:
        await chat.upload_chat_attachment("p",large)
    assert error.value.status_code==413
    large.read.assert_awaited_once_with(limit+1)
    text=await chat.upload_chat_attachment("p",UploadFile(filename="notes.md",file=BytesIO("文档".encode())))
    assert text=={"type":"document","filename":"notes.md","text":"文档"}
    image=await chat.upload_chat_attachment("p",UploadFile(filename="image.png",file=BytesIO(b"image")))
    assert image["type"]=="image" and image["data_url"].startswith("data:image/png;base64,")
