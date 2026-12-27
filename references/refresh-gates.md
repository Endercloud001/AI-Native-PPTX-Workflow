# 网页换图后该从哪一步恢复

1.2 项目会离线复用已登记且校验通过的网页图片。即使原站已把绿色封面换成橙色，同一页的 `main` 槽仍会显示上次下载的绿色封面。核对原站时，给[按槽下载命令](fetch-slots.md)加上 `--refresh`。

以下三行分别复用缓存、主动刷新、查看交付状态。页码使用大纲中的原页号。刷新时指定一页上的一个网页图槽，`--local` 不支持刷新。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --from-spec --slide 3 --slot-id main --update-spec --role coordinator --json
.\.venv\Scripts\python.exe -X utf8 scripts\fetch_media.py "decks\<slug>" --from-spec --slide 3 --slot-id main --refresh --update-spec --role coordinator --json
.\.venv\Scripts\python.exe -X utf8 scripts\recover_delivery.py "decks\<slug>" --json
```

普通命中的返回值有 `media[0].cache_hit = true`。主动刷新会重新下载，`changes` 列出同一网址下变化的原页、槽名以及两对摘要。比较 `old_raw_sha256` 和 `raw_sha256` 可判断下载字节是否改变。比较 `old_final_sha256` 和 `final_sha256` 可判断嵌入图片是否改变。例如 WebP 只改了容器元数据，转换后的 PNG 仍可能完全相同。

## 先核对已签收的正式稿

假设样稿选了第 1、2 页，原有两道批准、正式稿和签收记录都有效。主控在同一网址更新素材后，可按 `next_step` 恢复。

| 刷新结果 | 交付状态 | 下一步 |
| --- | --- | --- |
| 两对摘要都相同，署名等资料未改 | `recover_delivery.py` 仍返回 `deliver` | 保留签收。迁移项目的旧图片文件名也可继续使用。 |
| 第 1 页主图改变 | `gate2` | 保留大纲批准。重新构建、渲染并独审样稿，展示新样图后等待明确批准。 |
| 第 3 页主图改变 | `build` | 两道批准仍有效。直接重建正式稿，随后恢复状态应为 `render`。 |

两种换图都要重新渲染正式稿、独审和签收。即使旧的 `05_qa/qa_report.json` 仍显示 `passed`，默认的 `validate.py qa` 也会拒绝复用旧图证。对应的[登记与签收回归测试](../tests/test_v5_04_refresh_gates.py)还会核对同页另一槽的清单行、规格和图片字节。
