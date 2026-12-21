# 01: 初始化本地仓库骨架并裁剪封装 ppt-master 核心底座

**What to build:** 建立 Harness 无关的本地 Git 仓库基础结构，引入 `hugohe3/ppt-master` 的核心 SVG 转原生 DrawingML 转换器、模板拆解脚本与矢量图标资产，并裁剪掉 `edge-tts` 配音等非核心模块，在 Windows 本地跑通一个最小 Python 虚拟环境与“单页测试 SVG -> 原生可编辑 `.pptx`”烟雾测试。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] 仓库根目录包含规范的 `skills/`、`scripts/`、`templates/`、`contracts/`、`references/`、`decks/` 结构与 `.gitignore`（忽略 `.venv/`、`decks/*/05_qa/` 临时缓存等）。
- [ ] 已保留并验证 `ppt-master` 的 MIT 许可证与归属说明，且未引入 `edge-tts` 或无关演示附件。
- [ ] 在 Windows PowerShell + Python 3.10+ 虚拟环境中，一条命令即可将 1 页最小测试 SVG 编译为可在 PowerPoint 打开且文字/形状原生可编辑的 `.pptx`。
- [ ] 提供可重复运行的烟雾测试脚本，验证生成的 `.pptx` 含有原生文本与形状对象而非整页位图。
