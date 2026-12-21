# 08: 编写跨 Harness 渐进式 SKILL.md、Orca 配置与端到端实测验收

**What to build:** 编写面向 Codex、Antigravity 和 DeepSeek Harness 的标准 `skills/ppt-workflow/SKILL.md`（强制执行两道人工门禁与按阶段按需加载 `references/`）、落地根目录 `orca.yaml` 共享路径配置，并用一个真实主题完成从资料吸收到视觉巡检交付的端到端实测。

**Blocked by:** 02: 打通本地资料确定性解析与可选联网调研落盘, 06: 实现 Windows 真机 PowerPoint COM 优先的视觉渲染与拼图巡检 CLI, 07: 实现可插拔 AI 生图槽位与无 Key 优雅降级

**Status:** ready-for-agent

- [ ] `SKILL.md` 入口保持精简（渐进式披露，不把全套风格/图表规则一次性塞入上下文），显式写明门禁 1（锁 `02_outline.json`）与门禁 2（锁标杆样页）的强制暂停规则。
- [ ] 不含任何单一 Harness 专属工具硬编码，在 Codex、Antigravity、DeepSeek Harness 中均可按同一文档接力执行。
- [ ] 根目录 `orca.yaml` 正确共享 `.venv` 与 `templates/`，并附带在 Orca 中并行分章生成 `04_slides/slide_NN.svg` 后合并组装的简明操作指南。
- [ ] 完成 1 次真实端到端验收（涵盖：输入部分资料 + 选用 1 份导入模板 + 通过两道门禁 + 产出原生可编辑 `deck.pptx` + 通过 `render_qa.py` 视觉巡检无 P0 缺陷）。
