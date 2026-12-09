"""将技能目录与全局、项目开关合并成设置面板的视图。"""


def global_view(skill_loader, global_overrides):
    status = skill_loader.get_all_skills_status()
    skills = []
    scan_dirs = {k for k, v in skill_loader.skills.items() if v.get("type") == "scan_dir"}
    for sid, info in status.items():
        if info.get("source") != "marketplace" and sid in scan_dirs:
            continue
        enabled_default = info["enabled"]
        enabled_global = global_overrides.get(sid, enabled_default)
        skills.append({
            "id": sid,
            "name": info["name"],
            "description": info["description"],
            "enabled": enabled_global,
            "enabled_default": enabled_default,  # skills.json 原始值
            "overridden": sid in global_overrides,
            "source": info.get("source", "builtin"),
            "inject_to": info["inject_to"],
            "priority": info["priority"],
            "prompt_exists": info["prompt_exists"],
            "traits_match": info["traits_match"],
            "group": info["group"],
        })
    return {"skills": skills, "total": len(skills)}


def project_view(project_id, global_status, rows, global_overrides):
    project_map = {r["skill_id"]: r for r in rows}
    result = []
    # 全局 Skill
    for sid, info in global_status.items():
        override = project_map.get(sid)
        # 全局默认值（skills.json + global_skill_settings）
        enabled_global = global_overrides.get(sid, info["enabled"])
        # 项目级最终值
        enabled = bool(override["enabled"]) if override else enabled_global
        result.append({
            "id": sid,
            "name": info["name"],
            "description": info["description"],
            "source": "global",
            "enabled": enabled,
            "enabled_global": enabled_global,   # 全局默认（供「全局默认开/关」标签使用）
            "priority": info["priority"],
            "inject_to": info["inject_to"],
            "traits_match": info["traits_match"],
            "prompt_exists": info["prompt_exists"],
            "overridden": override is not None,
        })

    # 项目自定义 Skill（source='custom'）
    for row in rows:
        if row["source"] == "custom":
            result.append({
                "id": row["skill_id"],
                "name": row["custom_name"] or row["skill_id"],
                "description": "",
                "source": "custom",
                "enabled": bool(row["enabled"]),
                "priority": "medium",
                "inject_to": ["ChatAssistant"],
                "traits_match": {},
                "prompt_exists": True,
                "overridden": False,
            })

    return {"skills": result, "project_id": project_id}
