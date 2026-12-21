# AI Native PPTX Workflow Blueprint

本压缩包是一套可直接交给本地 Coding Agent（Codex、Antigravity、DeepSeek Harness）或在 [Orca](https://github.com/stablyai/orca) 中并行开工的架构蓝图，覆盖从“输入主题或部分资料”到“产出可编辑成品 `.pptx`”的完整本地工作流。

## 包含内容

- `SPEC.md`：完整架构规格书（含问题定义、用户故事、模块边界、数据契约、裁剪清单、测试策略与范围外清单）。
- `docs/adr/`：4 份不可逆架构决策记录（基线选型、CLI-first vs MCP、Windows 视觉验收、Orca 并行隔离）。
- `contracts/`：权威 JSON Schema（`outline.schema.json`、`spec.schema.json`）与 `orca.yaml.example`。
- `references/failure-modes-checklist.md`：视觉巡检与版式修稿的 8 类失败模式与修复顺序铁律。
- `issues/`：8 份按依赖拓扑排序的垂直切片工单（`01` 至 `08`），每份均标注显式 `Blocked by` 与验收标准，单个 Agent 上下文窗口即可独立完成一张工单。

## 推荐开工顺序

1. 新建本地 Git 仓库，将本目录内容解压至仓库根目录。
2. 按 `issues/01` 至 `issues/08` 的依赖边推进（或将无阻塞的分支工单在 Orca 的独立 `git worktree` 中并行委派给不同 Harness）。
3. 每张工单完成后，必须跑通对应的本地确定性校验脚本与真机渲染验收，再进入下游工单。

## 参考上游项目

- 主基线：[hugohe3/ppt-master](https://github.com/hugohe3/ppt-master)（MIT，SVG 转原生 DrawingML、模板拆解与图标库）
- 工程纪律参考：[Akxan/ppt-agent-skill](https://github.com/Akxan/ppt-agent-skill)（MIT，分步 JSON 契约与失败模式清单）
- 多 Agent 并行底座：[stablyai/orca](https://github.com/stablyai/orca)（git worktree 隔离、Orca CLI、Rich Previews）
- Phase 2 严格母版旁路参考：[tristan-mcinnis/pptx-from-layouts-skill](https://github.com/tristan-mcinnis/pptx-from-layouts-skill)

## Git仓库

已为此项目创建了Git远端：[Endercloud001/AI-Native-PPTX-Workflow](https://github.com/Endercloud001/AI-Native-PPTX-Workflow)，接手实施的Agent可以将本项目实施为一个Git项目。
