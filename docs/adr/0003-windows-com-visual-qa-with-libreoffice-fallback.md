# Windows 视觉验收优先采用 PowerPoint COM，LibreOffice 作为自动兜底

我们决定在 `render_qa.py` 中优先调用 Windows 本机 Microsoft PowerPoint COM 自动化导出逐页 PNG，仅在未检测到桌面版 PowerPoint 时自动降级至 LibreOffice Headless 转 PDF 再出图。原因是中文字体回退、行高计算和 DrawingML 文本框换行在 PowerPoint 与 LibreOffice 之间存在细微差异，真机 PowerPoint 渲染才能保证“Agent 看到的图”与“最终打开演示的画面”一致。

## Consequences

- PowerPoint COM 脚本必须做好进程句柄清理与超时保护，避免后台残留僵尸 `POWERPNT.EXE` 锁死 `.pptx` 文件。
- 降级到 LibreOffice 时，脚本必须在 `qa_report.json` 中显式标记 `renderer: "libreoffice_fallback"`，提醒用户最终在 PowerPoint 中快速复核一次。
