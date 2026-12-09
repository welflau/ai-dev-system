---
name: director-deliver
description: 汇总交付清单 video_package
x-workflow:
  version: 1
  stage_id: director_deliver
  stage_name: 成片交付
  consumes:
    - kind: video_clip
      mode: path
    - kind: video_brief
      mode: path
    - kind: shot_prompts
      mode: path
  produces:
    - kind: video_package
      glob: "video_package.json"
    - kind: video_cover
      glob: "video_cover.png"
    - kind: video_master
      glob: "成片.mp4"
  required_traits:
    all_of:
      - category:video
      - pipeline:video
  required_ticket_type:
    none_of: [bug-fix, rollback, polish]
  priority: 80
  pipeline_view_contrib:
    group: video_pipeline
    create_if_missing:
      name: 视频制片
      icon: 🎬
      insert_after: requirement_analysis
x-runner:
  version: 1
  builtin_tools:
    - write_file
    - read_file
    - gen_image
    - assemble_video
  outputs:
    root: "works/{work_slug}"
    write_mode: repo
    allowed_exts: ["md", "json", "txt"]
    globs:
      - "video_package.json"
      - "video_cover.png"
      - "成片.mp4"
  budget:
    max_rounds: 6
    max_seconds: 600
    max_tokens: 20000
---

# 成片交付

核对简报中的总段数与 `works/<slug>/video/` 实际文件，写入 `works/<slug>/video_package.json`：mode、backend、clips[{filename,path,bytes}]、missing[]。委托只要分段时不拼接。若委托明确需要整片，且为支持的 720p 有声片，调用 `mcp__skill_io__assemble_video`（API 工具名 `assemble_video`），成功才把工具返回的真实路径写入 master；缺片或合成失败保留原片并说明原因。

Animated Explainer：读 `director-knowledge/modes/animated-explainer/video-cover-image-guide.md`，用 `gen_image` 生成封面，保存为 `works/<slug>/video_cover.png`（沿用已确认人物与 style）。其他 Mode 可跳过封面。
