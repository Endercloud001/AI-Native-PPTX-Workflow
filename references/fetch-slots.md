# 1.2 和 1.3 同页下载与本地裁切

命中已有网页图时不访问原站。要重新检查同一网址的内容，参见[主动刷新与审批恢复](refresh-gates.md)。

只换第 2 页右图时，用 `--slide 2 --slot-id right`。页码取自设计规格中的 `slide_number`，即使样稿只含这一页，也仍写 2。先在 [多槽配图规格](media-slots.md) 中声明 `left` 和 `right`，在已有 SVG 的两张 `<image>` 上分别写 `data-slot-id="left"` 和 `data-slot-id="right"`。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --slide 2 --slot-id left --from-spec --update-spec --role coordinator --json
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --slide 2 --slot-id right --local "decks\<slug>\00_raw\双幅.webp" --crop 640 0 1280 360 --credit "工作室原图" --update-spec --role coordinator --json
```

- 第一条读取左槽的 `web_photo` 和 `source_url`。指定新网址时将 `--from-spec` 换成 `--url "https://example.org/new.webp"`。不带页码和槽名的 `--from-spec` 会处理全稿所有已填网址的网页图。
- 第二条取 1280 × 360 原图的右半幅，输出 640 × 360 的 PNG。`--crop` 只用于本地文件。四个整数依次为按 EXIF 校正方向后的左、上、右、下像素坐标。右边和下边不计入选区。裁切框必须在图内，裁后宽度默认至少 640 像素，可通过 `--min-width` 调整。
- 同一槽重复导入相同原始字节时，省略 `--crop` 会保留现有裁切。改取左半幅可指定 `--crop 0 0 640 360`。换成不同原图后需重新指定裁切范围。新图仍沿用原署名时，明确传入 `--credit`。
- 未指定唯一目标、槽名拼错或在 1.1 项目使用新参数时，命令拒绝写入。只有主控能用 `--update-spec --role coordinator` 回写。未回写的候选记录保存在 `.tmp/media-pending/`，现有 SVG 和两份清单保持不变。

主控也可以采用已核对的候选记录。将下方路径换成获取结果里的 `proposal_path`，路径从项目根目录算起。如果目标槽已改变，命令会拒绝过期记录。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\media_slots.py "decks\<slug>" --adopt ".tmp/media-pending/media-<digest>.json" --role coordinator --json
```

## 核对替换结果

检查 `04_slides/assets/media_manifest.json` 中同页的两条记录。网页图的 `cache_key` 是网址 UTF-8 字节的 SHA-256，本地整图用 `raw_sha256`。裁切图取紧凑 JSON 数组 `[raw_sha256,[left,top,right,bottom]]` 的 SHA-256。因此同一张双幅图可有相同的原始摘要和不同的缓存键。`final_sha256` 对应实际嵌入的 PNG 或 JPEG。

从生成图改成本地图时，只有目标槽从 `assets_manifest.json` 转到 `media_manifest.json`，失效的提示词、来源和署名随之清除。核对另一槽的清单行、SVG 引用和原生图片字节都与替换前相同。回归用例见 [test_v5_04_fetch_slots.py](../tests/test_v5_04_fetch_slots.py)。

## 取图时检查放大风险

一张 310 × 100 的双幅图只取左半张，放进 513 × 300 的框，实际保留的 155 × 100 像素要放大约 3.31 倍。画面还没画时，可以在取图命令里给出单个槽的画布坐标与宽高。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --slide 2 --slot-id left --local "decks\<slug>\00_raw\双幅.png" --crop 0 0 155 100 --target-box 42 120 513 300 --min-width 1 --json
```

1.1 和 1.2 继续使用默认 640 像素的取图下限。示例在 1.2 中明确选择小图。1.3 默认接受有效的小图，仍可用 `--min-width` 单独指定下限。批量 `--from-spec` 按原页与槽名逐一读取 SVG 上的实际框，识别 `data-slot-id` 和 `data-pending-image-slot`。已有框优先于命令中的预计框。离线缓存命中时仍重算。

读取 `placement_reviews`，按 `slide_number` 和 `slot_id` 找到对应的 `effective_px`、`target_box` 及 `scale`。倍率按框宽比与框高比的较大值估算，等比留白时实际倍率可能更小。

| 状态 | 如何处理 |
| --- | --- |
| `review` | 至少一条边需要放大。复看投影尺寸下的细节，必要时换图。 |
| `within_target` | 两个方向都有足够像素。仍要检查清晰度和内容。 |
| `unknown` | 缺尺寸、复杂裁切或不支持的变换。补框或看实图，不生成可豁免的标识。 |
| `exception` | 本次报告记录了针对该次放置的例外理由。 |

例如一张低分辨率线稿放大后仍看得清每根线，可在同一命令追加 `--review-exception <placement_id> "投影尺寸下三根引线仍分开"`。标识绑定项目、画布、原页、槽位、原始和成品字节、裁切范围及目标框。即使两次裁切得到相同像素，裁切起点变化也要重新复看。例外随本次报告返回，不改媒体清单，不授予签收资格。自制夹具见 [test_v6_media_review.py](../tests/test_v6_media_review.py)。
