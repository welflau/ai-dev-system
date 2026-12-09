# 用定稿提示词生成片段

像 `works/<slug>/prompts/片段02.md` 这样的路径相对于项目根。当前作品目录名在 `works/.current-slug`。用 `read_repo_file` 读取确定的文件即可。

试片调用 `mcp__skill_io__gen_video`。批量调用 `mcp__skill_io__gen_video_batch`，不包含已通过的片段 1。CLI 的 `clips` 是 JSON 数组字符串。按简报后端选择对应参数。

LightAI 可灵，有声片段示例：

```json
{"filename":"片段02.mp4","duration":10,"prompt":"这里填写此段定稿镜头和完整普通话台词","engine":"kling","ref_images":["works/<slug>/refs/characters/<实际文件名>.png"],"sound":true}
```

MiniMax H3，多参考片段示例（简报或批量调用顶层 `backend=minimax_h3`）：

```json
{"filename":"片段02.mp4","duration":8,"prompt":"填写定稿镜头","ref_images":["works/<slug>/refs/characters/<角色图>.png"],"ref_audio":["works/<slug>/voices/<音色参考>.wav"]}
```

H3 文生视频省略素材；指定首尾帧时改用 `first_frame` 和可选的 `last_frame`，不与多参考混用。H3 无 `engine` 或 `sound` 开关，参考音频不能保证生成指定旁白。规格与限制见[各后端能力](backends.md)。

将占位文字换成工作包的真实内容。顶层 `work_slug` 填目录名，画幅和分辨率沿用已确认规格。阻塞期间不要重复提交；成功与否看逐段返回结果和真实 MP4。
