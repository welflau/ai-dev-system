"""资产路径检查和编辑器导入，供后台图片、Agent 和 MCP 入口共用。"""
import config
import database
import utils
from pathlib import Path as _P
import pathlib
from engines.ue_python_bridge import run_python


async def run_editor_python(code: str, project_id: str = "", timeout: float = 60.0) -> dict:
    return await run_python(code, project_id=project_id or None, timeout=timeout)


async def import_asset(
    asset_id: str,
    project_id: str,
    ue_dest_path: str = "/Game/Textures/AI",
    asset_name: str = "",
    timeout: float = 60.0,
    *, run_editor=run_editor_python,
) -> dict:
    """ue_import_asset 核心逻辑，供 MCP tool 和 ue_editor.py 共用"""

    # ── 1. 查资产，获取本地绝对路径 ──────────────────────────────
    row = await database.db.fetch_one("SELECT * FROM art_assets WHERE id = ?", (asset_id,))
    if not row:
        return {"success": False, "message": f"资产 {asset_id} 不存在于 art_assets 表"}

    rel_path = row.get("file_path", "")
    if rel_path and config.settings.ART_ASSETS_LOCAL_PATH:
        abs_path = str(pathlib.Path(config.settings.ART_ASSETS_LOCAL_PATH) / rel_path)
    elif rel_path:
        abs_path = rel_path
    else:
        # 降级：从 image_requests 取 result_path（绝对路径）
        img_req = await database.db.fetch_one(
            "SELECT result_path, result_url FROM image_requests WHERE id = ?", (asset_id,)
        )
        if img_req and img_req.get("result_path"):
            abs_path = img_req["result_path"]
        else:
            return {"success": False, "message": "资产无本地文件路径，无法导入 UE（请配置 ART_ASSETS_LOCAL_PATH）"}

    abs_path = abs_path.replace("\\", "/")

    # ── 1.5 路径归一化 + 越权拦截（对标 MagicAI fix_output_path）──
    # 防止 file_path 越出资产库 / 会话素材目录，也避免路径被 f-string
    # 拼进 UE Python 代码时注入非法字符。
    from config import DATA_DIR
    _resolved = _P(abs_path).resolve()
    _allowed_roots = []
    if config.settings.ART_ASSETS_LOCAL_PATH:
        _allowed_roots.append(_P(config.settings.ART_ASSETS_LOCAL_PATH).resolve())
    _allowed_roots.append((_P(DATA_DIR) / "session_materials").resolve())
    if not any(str(_resolved).startswith(str(r)) for r in _allowed_roots):
        return {"success": False, "message": "文件路径越出资产库/会话素材范围，拒绝导入"}
    abs_path = str(_resolved).replace("\\", "/")

    if not pathlib.Path(abs_path).exists():
        return {"success": False, "message": f"本地文件不存在：{abs_path}"}

    # ── 2. 确定资产名 ─────────────────────────────────────────────
    if not asset_name:
        short_id = asset_id.replace("IMG-", "").replace("-", "")[:8]
        asset_name = f"T_{short_id}"

    # ── 3. 验证 UE 路径格式 ───────────────────────────────────────
    if not ue_dest_path.startswith("/Game/"):
        return {"success": False, "message": "ue_dest_path 须以 /Game/ 开头，如 /Game/Textures/AI"}

    ue_full_path = f"{ue_dest_path.rstrip('/')}/{asset_name}"

    # ── 4. 构造并执行 UE Python 导入代码 ──────────────────────────
    import_code = f"""
import unreal

task = unreal.AssetImportTask()
task.filename = r"{abs_path}"
task.destination_path = "{ue_dest_path}"
task.destination_name = "{asset_name}"
task.automated = True
task.replace_existing = True
task.save = True

unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

imported = unreal.EditorAssetLibrary.does_asset_exist("{ue_full_path}")
print(f"IMPORT_OK={{imported}}")
print(f"UE_PATH={ue_full_path}")
"""

    result = await run_editor(import_code, project_id=project_id, timeout=timeout)

    if not result.get("success"):
        err = result.get("error", "未知错误")
        if "no_node" in str(err):
            return {
                "success": False,
                "message": "UE Editor 未启动或 Remote Execution Server 未开启，请先在 Editor 中启用 Project Settings → Plugins → Python → Enable Remote Execution Server",
            }
        return {"success": False, "message": f"导入失败：{err[:300]}"}

    stdout = str(result.get("stdout") or "") + str(result.get("result") or "")
    if "IMPORT_OK=True" not in stdout:
        return {
            "success": False,
            "message": f"导入命令执行但未确认成功，请检查 Content Browser。输出：{stdout[:200]}",
        }

    # ── 5. 回写 art_assets.ue_path ────────────────────────────────
    await database.db.execute(
        "UPDATE art_assets SET ue_path=?, last_used_at=? WHERE id=?",
        (ue_full_path, utils.now_iso(), asset_id),
    )

    return {
        "success": True,
        "ue_path": ue_full_path,
        "local_path": abs_path,
        "message": f"已导入 {asset_name} → {ue_full_path}",
    }
