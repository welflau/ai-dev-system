"""按本次缺少封面的项目查询；工单结果优先于活动日志。"""
import re

_SCREENSHOT = re.compile(r"(docs/[^\s\"'\\]+?\.(?:png|jpg|jpeg|webp))", re.IGNORECASE)


def _collect(rows, result):
    for row in rows:
        pid = row["project_id"]
        if pid not in result:
            matches = _SCREENSHOT.findall(str(row["body"] or "").replace("\\\\", "/"))
            if matches:
                result[pid] = matches[-1]


async def historical_paths(store, ids):
    result = {}
    for offset in range(0, len(ids), 400):
        group = ids[offset:offset + 400]
        marks = ",".join("?" for _ in group)
        rows = await store.fetch_all(
            f"SELECT project_id, result AS body FROM tickets WHERE project_id IN ({marks}) "
            "AND result LIKE '%screenshots%' ORDER BY updated_at DESC, id DESC", tuple(group),
        )
        _collect(rows, result)
        missing = [pid for pid in group if pid not in result]
        if not missing:
            continue
        marks = ",".join("?" for _ in missing)
        rows = await store.fetch_all(
            "SELECT project_id, body FROM (SELECT project_id, detail AS body, ROW_NUMBER() OVER "
            "(PARTITION BY project_id ORDER BY created_at DESC, id DESC) AS rn FROM ticket_logs "
            f"WHERE project_id IN ({marks}) AND action IN ('complete','accept','reject','skill_step_done') "
            "AND detail LIKE '%screenshots%') WHERE rn <= 400 ORDER BY rn", tuple(missing),
        )
        _collect(rows, result)
    return result
