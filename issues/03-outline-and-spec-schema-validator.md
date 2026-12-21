# 03: 实现大纲与单页规格的确定性 JSON/SVG 边界校验器

**What to build:** 基于 `contracts/outline.schema.json` 与 `contracts/spec.schema.json` 实现确定性校验 CLI，对阶段 2 的 `02_outline.json`、阶段 3 的 `03_spec.json` 以及阶段 4 的单页 SVG 进行硬门禁校验，阻断不合规的中间产物进入下游。

**Blocked by:** 01: 初始化本地仓库骨架并裁剪封装 ppt-master 核心底座

**Status:** ready-for-agent

- [ ] `validate` CLI 支持 `outline`、`spec`、`svg` 三个子命令，全部通过返回退出码 `0`，失败返回非零退出码并输出精确到页码与字段路径的可读错误列表。
- [ ] `outline` 校验除 Schema 外，额外检查 `slide_number` 连续递增、内容页必须包含有效 `source_refs`（或显式标注无外部事实依赖）以及禁止连续 4 页及以上全为 `high` 密度。
- [ ] `svg` 校验检查固定 16:9 `viewBox`、合法 XML 解析、禁止内嵌 `<script>` 或外部未解析字体依赖，并拦截已知会导致 DrawingML 退化为位图的写法。
- [ ] 配套行为测试覆盖合法 fixture 与至少 6 种常见违规 fixture。
