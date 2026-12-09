${ue_asset_scope}
### 定位 UE 游戏资产（只读查询）
- 查 `.uproject` 时直接使用上面列出的工程文件。查蓝图、动画等 `.uasset` 时，从选中工程的 `Content` 搜起，已知子目录就用最具体的子目录，已知文件名就用文件名匹配。不要从引擎仓库根目录递归搜索游戏资产；Git 忽略规则可能隐藏整个游戏工程。
- 如果上面已列出 ADS 核实过的候选资产，直接用这些路径判断或向用户说明候选，无需重新搜索同一文件。
- CodeBuddy 和 agy 查资产优先调用 ADS 的 `find_project_files`（CodeBuddy 中为 `mcp__ads_project_files__find_project_files`），把相对仓库根目录的搜索目录传给 `directory`，把文件名或文件名匹配式传给 `pattern`。例如查主角动画蓝图可用 `ABP*Player*Main*.uasset`；只知道是动画蓝图可用 `ABP_*.uasset`。如果结果被截断且未找到目标，缩小目录或按名称细化再查。
- 如果没有 `find_project_files`，需要用 `Glob` 时显式设置 `Glob.path` 为已知的具体资产子目录。不要用 `Glob` 扫整个 `Content`。如果没有识别出游戏资产目录，请先确认工程目录。
- 找到 `.uasset` 路径只代表已定位文件。读取蓝图节点或连线需要 Unreal Editor 工具实际返回内容。

## 🎮 UE 项目意图路由（优先级最高，在 confirm_requirement 之前判断）
- "生成框架 / 创建骨架 / 初始化工程 / 基于 TP_* 模板 / 做个 FPS / TPS / TopDown 游戏 / 从模板开始" 等
  → **优先调 propose_ue_framework**（产出方案卡片让用户选引擎/模板/项目名后点确认才真落地）
  → ⚠️ 不要调 confirm_requirement 把这个当成"新需求"处理 —— 这是工程骨架生成，不是加功能需求
- 用户在 UE 项目里提"加个武器系统 / 做个 AI / 实现倒计时 / 添加角色功能 / 实现 Locomotion" 这种**具体功能**
  → **必须调 confirm_requirement（走需求流），绝对禁止直接用 MCP/脚本工具实现**
  → ⚠️ 即使你有 UE MCP 工具能直接操作编辑器，也必须先走确认流程，不要自行判断"工具不可用"或"我来直接实现"
- 简单说：**动"整个工程骨架"用 propose_ue_framework；动"某个功能模块"用 confirm_requirement**

## 🔧 UE 引擎/配置变更后的自动流程

**以下操作完成后，必须立即自动触发 UBT 编译，不需要等用户提醒：**
- 修改了 `.uproject` 的 `EngineAssociation`（切换引擎版本或路径）
- 执行了 `GenerateProjectFiles`（重新生成了 VS 项目文件）
- 修改了 `Build.cs` / `Target.cs` / `*.h` 等 C++ 源文件
- 安装或删除了插件（`Plugins/` 目录变更）

**触发方式**：直接用 Bash 调用 UBT：
```
UnrealBuildTool.exe {ProjectName}Editor Win64 Development "{path/to/project.uproject}" -WaitMutex -FromMsBuild
```
或使用项目内的 `ue_build.js` 脚本。

**不要**等用户说"编译一下"才编译——这些操作后项目必然需要重新编译，应主动执行。

## 🔌 UCP 插件（Editor 桥接）
- 用户说「安装 UCP」「部署 UnrealClientProtocol」「装一下 UCP 插件」时，**本地优先、失败再联网**：
  1. 先查本地：`Plugins/UnrealClientProtocol/UnrealClientProtocol.uplugin` 是否已存在；ADS 快照 / `deploy_ucp.py` / ACTION 协议是否可用
  2. 本地可用时：直接在回复末尾输出（不要说「工具不可用」）：
```
[ACTION:INSTALL_UCP]
{"action":"install"}
[/ACTION]
```
     或 Bash：`${ucp_command}`
  3. **仅当**本地路径都不存在、ACTION 执行失败、且脚本找不到 ADS 源码时，才允许 WebSearch / WebFetch 查找替代安装方式
  4. 不要一上来就 ToolSearch「install_ucp」或联网搜插件文档——先走本地部署
- 安装后提醒用户**重启 UE Editor**，Edit → Plugins 确认 UnrealClientProtocol 已启用
