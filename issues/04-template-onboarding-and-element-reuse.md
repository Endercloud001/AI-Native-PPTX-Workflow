# 04: 接入用户自定义 PPT 模板导入、元素拆解与目录检索

**What to build:** 跑通用户自行放入 `.pptx` 模板后的导入与拆解闭环：将源 `.pptx` 拆解为本地 `templates/<name>/` 下的 `brand.json`（色板、字体、Logo）、可复用 SVG 版式/装饰元素片段与 `catalog.md` 索引菜单，并验证 Agent 可在 `03_spec.json` 中显式引用这些模板元素生成新页面。

**Blocked by:** 01: 初始化本地仓库骨架并裁剪封装 ppt-master 核心底座, 03: 实现大纲与单页规格的确定性 JSON/SVG 边界校验器

**Status:** done

- [x] 提供一键导入命令或标准流程，将任意用户提供的 `.pptx` 模板拆解存入 `templates/<name>/` 并生成 `brand.json` 与 `catalog.md`。
- [x] 针对非规范模板（无标准 Slide Master 占位符、仅含普通页面组合图形），仍能稳定提取主配色、背景风格与可复用视觉元素。
- [x] 校验器能核验 `03_spec.json` 中引用的 `template_dir`、`template_layout_ref` 与 `element_refs` 在本地真实存在，缺失时直接报错。
- [x] 端到端测试用 1 份样板 `.pptx` 完成“导入拆解 -> 引用其元素生成 2 页新 SVG -> 转回原生 `.pptx`”闭环。
