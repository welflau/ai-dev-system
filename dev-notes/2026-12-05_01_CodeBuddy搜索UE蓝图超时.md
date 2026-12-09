# CodeBuddy 在 UE 项目聊天中搜索蓝图超时

日期：2026-12-05 · 范围：OG_D、CodeBuddy、UE 项目聊天

## 现场表现

在 OG_D 项目聊天发送「读取主角的 ABP」后，CodeBuddy 在 UE5 引擎仓库根目录发起三个递归 `Glob`。工具没有返回结果，ADS 等待 120 秒后中止。这个问题与 [agy 的 P4 命令授权](2026-12-04_02_agy项目聊天P4权限与任务状态.md) 是两件事。

![发起了三个递归 Glob，均未返回结果](assets/2026-12-05-codebuddy-ue-glob.png)

![ADS 中止了超时的 CLI 调用](assets/2026-12-05-codebuddy-ue-timeout.png)

## 原因和验证

- ADS 仓库路径指向 `UE5`，游戏工程实际在 `IMMO_Client/IMMO_Client.uproject`。引擎仓库的 `.gitignore` 包含 `/IMMO_Client/`，验证过从仓库根目录使用随 CodeBuddy 安装的搜索程序会漏掉这个游戏工程。现有日志没有说明 CodeBuddy 内部为何一直没有返回结果。
- 用同一 CodeBuddy 和模型显式限定到蓝图所在目录，`Glob` 约 0.4 秒返回。只限定到整个 `IMMO_Client/Content` 仍然太宽，44 秒内没有返回。

## 解决方案和复查步骤

1. 保留 `UE5` 作为 ADS 的仓库目录和 P4 工作目录。ADS 会识别仓库根目录或一级子目录中的 `.uproject`，并把已存在的 `Content` 告诉 CLI。
2. 对「读取主角的 ABP」或指定了资产文件名的查询，ADS 先在游戏工程的 `Content` 内核实候选，再把已找到的路径交给模型。CodeBuddy 的 UE 项目聊天用 ADS 的 `find_project_files` 替代内置 `Glob`。两种查询共享搜索器，以 6 秒为搜索预算；结果被截断且缺少目标时应缩小目录或细化文件名。没有改动 `.gitignore` 或 P4 授权。
3. 重启 ADS 后，在 OG_D 开一个新聊天发送「先定位主角的 ABP 并给出路径，再用 UE 编辑器工具读取蓝图」。若需要继续查找，在「思考与执行」确认 `find_project_files` 的 `directory` 是 `IMMO_Client/Content` 或更具体的目录。在真实工作区，ADS 文件查询已找到 `IMMO_Client/Content/OG2/Gameplay/3C/Character/Animation/Blueprints/Main/ABP_PlayerMain_TPP_Template.uasset`。
4. 要读取蓝图节点和连线，需要打开目标工程的 Unreal Editor，并使用编辑器工具读取蓝图。文件查询只返回路径。

改动后，ADS 用原话在真实 OG_D 工作区复测，约 6 秒核实了目标蓝图和另外两个变体的路径。同一模型的独立 CodeBuddy 复跑没有调用 `Glob`，回复约 23 秒结束，但没有列出目标路径；编辑器内读取尚未验证。项目提示、CLI 流和项目聊天的相关回归测试共 87 项通过。
