# 1.2 和 1.3 按槽位生成和替换图片

要重画第 2 页右图，先在项目的 `03_spec.json` 中找到原页码为 2、`slot_id` 为 `right` 的 `image_slots` 条目。它应使用 `ai_generate`，并提供 `prompt`、`aspect_ratio` 和 `fallback_mode`。已有 SVG 需要用 `<image data-slot-id="right" .../>` 标出该图。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\generate_assets.py "decks\<slug>" --slide 2 --slot-id right --update-spec --role coordinator --json
```

普通调用先核对该槽已有的图片、提示词摘要、宽高比、服务和模型。缓存有效时可离线复用。修改提示词后，下一次调用会用新提示词生成图片。要保留提示词、重新取一张结果，使用 `--refresh`。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\generate_assets.py "decks\<slug>" --slide 2 --slot-id right --refresh --update-spec --role coordinator --json
```

- `--slide` 与 `--slot-id` 成对使用，刷新也需要这两个参数。槽名错误或目标为本地图、网页图时，命令在请求生成服务前退出。省略三项参数则处理全稿所有生成槽。1.1 继续使用原有单图命令。
- 同页两槽可以用相同提示词和模型，此时 `cache_key` 可以相同。清单按原页码与槽名分别登记，`raw_sha256` 对应服务返回的原图，`final_sha256` 对应实际嵌入的 PNG。不同的 PNG 使用不同文件名，替换右图不会改写左图的文件。
- 未配置服务且目标无有效缓存，或显式刷新遭遇服务失败时，命令以退出码 0 返回 `degraded_to_vector_only`。主控回写会把原先标记过的 `<image>` 换成带 `data-pending-image-slot` 的空组，保留位置和尺寸。恢复服务后按同一页和槽名重试，图片会回到原位。

## 接收其他成员生成的图片

只有主控能用 `--update-spec --role coordinator` 更新规格和已有的 SVG 引用。未加 `--update-spec` 的结果先写入 `.tmp/media-pending/`，首次获取和替换都不会改写在用的清单。主控核对结果后，用 JSON 报告中 `proposal_path` 对应的项目相对路径接收图片，无需再请求一次生成服务。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\media_slots.py "decks\<slug>" --adopt ".tmp/media-pending/assets-<摘要>.json" --role coordinator --json
```

核对 `04_slides/assets/assets_manifest.json` 中目标槽的 `prompt_hash`、`cache_key` 和两份摘要。改用本地或网页图时，按[配图槽位说明](media-slots.md)用 `fetch_media.py` 指定同一页和槽名，回写后该槽的生成记录与过期提示词应已移除，新来源见 `media_manifest.json`。
