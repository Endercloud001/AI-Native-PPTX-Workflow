# 06: 实现 Windows 真机 PowerPoint COM 优先的视觉渲染与拼图巡检 CLI

**What to build:** 构建阶段 5 的真机渲染验收脚本：在 Windows 上优先调用桌面版 Microsoft PowerPoint COM 导出逐页高清 PNG，未安装桌面版 Office 时自动降级至 LibreOffice Headless；随后自动拼接 `05_qa/contact_sheet.png`（带页码角标）并初始化 `qa_report.json` 供多模态 Agent 盯图修稿。

**Blocked by:** 05: 实现单页独立构建与原生可编辑 PPTX 单点组装

**Status:** ready-for-agent

- [ ] 在装有桌面版 PowerPoint 的 Windows 机器上，自动调用 PowerPoint COM 导出逐页 16:9 高清 PNG，且执行完毕后无僵尸 `POWERPNT.EXE` 进程或文件句柄泄漏。
- [ ] 支持 `--renderer auto|powerpoint|libreoffice` 参数；在 `auto` 模式下检测不到 PowerPoint COM 时自动降级至 LibreOffice 并在 `qa_report.json` 显式标注所选引擎。
- [ ] 自动生成带页码标签的 `05_qa/contact_sheet.png` 总览图，支持在 Orca Rich Previews 或多模态 Agent 中一图速览全稿。
- [ ] 配套测试验证导出 PNG 数量与 `.pptx` 页数严格一致、单张图尺寸合规且非空白。
