# 1.1 单图迁入 1.2 的隔离演练

默认只读，缺少发布历史时仍能预览。正式升级使用[已登记的 1.2 发布提交](../contracts/v1.2/README.md) `760ac83` 及其完整 Git 历史。脚本核验两版登记、工具和冻结契约。下文仅在隔离副本中演练，写入命令带 `--development`。正式批次的应用、恢复和回退均不带此参数。

## 预览原页和两份清单

在仓库根目录运行。下例假设隔离副本放在临时目录。

```powershell
$copy = Join-Path $env:TEMP '1.2 隔离演练'
.\.venv\Scripts\python.exe scripts\migrate_slots.py "$copy" --json
```

`pages` 逐页列出原 `image_slot` 与 `image_slots`，单图进入原页的 `main`。两份旧清单的版本号为 `1.0`。从未生图的项目可缺少 `assets_manifest.json`，升级会生成空清单。声明了配图却缺少相应记录时会阻断，重复记录、SVG 引用不唯一、原包中图片不符也会阻断。

`needs_input` 会列出缺少的原图和模型。把当时收到的原始文件放入副本，例如 `00_raw`。在副本根目录写 UTF-8 的 `proof.json`，只填需要补证的页。

```json
{
  "pages": [
    {"slide_number": 1, "raw_path": "00_raw/source.webp"},
    {"slide_number": 2, "raw_path": "00_raw/generated.webp", "model": "original-model-id"}
  ]
}
```

网页旧清单的 `sha256` 标识网址。迁移会离线重做原图转换，逐字节比对最终文件，再分别记录原图和成品摘要。生图还核对服务商、模型、提示词、宽高比和旧文件名里的缓存键。明确记为 `degraded_to_vector_only` 的页保留回退原因，不填图片摘要。旧本地记录已含原始字节摘要，若原图已转换且副本中找不到它，仍须补交原始文件。路径都相对于目标副本，程序不会按旧绝对路径读取其他项目。

## 显式应用与重新审批

```powershell
.\.venv\Scripts\python.exe scripts\migrate_slots.py "$copy" --inputs proof.json --json
.\.venv\Scripts\python.exe scripts\migrate_slots.py "$copy" --development --apply --inputs proof.json --json
```

没有缺项时可省去 `--inputs proof.json`。先核对 `preview` 中的 `contracts`、`pages` 及 `manifests`，再单独执行应用命令。`applied` 返回批次号。重复应用同一已完成批次得到 `current`。

每批保留 `.slot-migration/<batch>/before/`、`stage/`、两版契约、计划与文件摘要。快照覆盖 `00_raw`、`01_sources`、大纲、规格、`04_slides`、`05_qa` 和 `06_output`。历史审批、独审和签收仅供追溯。升级后两门均为待批准，旧报告的工作副本清除签收记录，状态为 `pending_visual_review`。重新展示门 1 并停下等待明确回复，批准后重建样稿、真实渲染和独审，再展示门 2 并停下等待明确回复。全稿须重新构建、渲染、独审并通过项目级 QA。

## 中断与回退

```powershell
.\.venv\Scripts\python.exe scripts\migrate_slots.py "$copy" --development --recover --json
```

切换或回退中断时先停下其他写入进程。`--recover` 复核原批次、清单、契约、快照和已安装文件后继续操作。移走或修改过批次内容会阻断恢复。暂存时若尚未发布 `current.json`，原项目未切换，可以重新应用。

回退使用应用时返回的批次号和 `contracts/v1.1/release.json` 登记的完整工具提交号。

```powershell
$batch = (Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $copy '.slot-migration/current.json') | ConvertFrom-Json).batch_id
$tool = (Get-Content -Raw -Encoding UTF8 -LiteralPath 'contracts/v1.1/release.json' | ConvertFrom-Json).tool_revision
.\.venv\Scripts\python.exe scripts\migrate_slots.py "$copy" --development --rollback $batch --tool-version $tool --json
```

回退先撤销 1.2 的输出和签收，将七个受管路径的当前内容保存在该批的 `revoked/`，再恢复同一批 1.1 数据。用登记的 1.1 工具打开恢复后的项目。原审批及原 QA 仍只保存在历史快照中，恢复后的工作副本不能直接签收。
