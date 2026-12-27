# 1.2 和 1.3 配图槽位

新稿默认 1.3，使用 `contracts/v1.3/`。显式声明 1.2 的独立项目从 `contracts/v1.2/` 读取大纲、设计规格和 QA 契约。1.1 项目仍使用原有 `image_slot` 与旧清单，读取时可把单图视为 `main`，不会因此改写项目。正式迁移使用[已登记的 1.2 发布版本](../contracts/v1.2/README.md)及其完整 Git 历史。

## 按原页与槽名定位

每页的 `image_slots` 是数组。第 2 页和第 7 页可各有一个 `main`，同一页不能重复。先声明获取方式、宽高比及降级方式。生成图还需给出提示词。以下为下载图示例。

```json
{
  "slot_id": "main",
  "acquisition_mode": "web_photo",
  "source_url": "https://example.org/source.webp",
  "aspect_ratio": "16:9",
  "fallback_mode": "vector_only"
}
```

在 SVG 的对应 `<image>` 上写 `data-slot-id="main"`。已有占位图时，主控更新图片会同步改写其 `href`。尚未绘制的页面需在绘制时使用结果中的相对地址。规格中的 `resolved_asset_path` 从项目根目录起算，SVG 的 `href` 从 `04_slides` 起算。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --from-spec --slide 2 --update-spec --role coordinator --json
.\.venv\Scripts\python.exe -X utf8 scripts\generate_assets.py "decks\<slug>" --update-spec --role coordinator --json
```

只有主控可以将结果写回设计规格和已标记的 SVG。获取素材但未回写时，先核对清单与原页，再由主控完成登记。未配置生成服务时，降级记录须明确给出原因，不得沿用旧图的路径。

## 复核证据

`04_slides/assets/media_manifest.json` 登记下载与本地导入，`assets_manifest.json` 登记生成结果。两份清单与规格同版。每个已解析槽的来源、缓存键、原始字节摘要和最终文件摘要要与当前图对应。生成缓存还要核对服务、模型和提示词摘要。发现缺行或文件损坏时，从同一批快照还原后再获取。

`validate.py spec` 可以检查尚未配图的计划。构建时，每个入选页的配图都须已有清单、对应的 SVG 引用和原生 PPTX 中的实际图片，或已明确降级。构建按原页比对图片字节与出现次数。渲染仍产出待审报告，交付继续按两道人工审批、独审和真机复看执行。
