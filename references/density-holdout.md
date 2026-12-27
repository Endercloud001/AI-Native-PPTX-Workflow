# 用新讲稿复测密度提示（T21）

密度复测只回答一个问题，现场讲解时哪些原页值得再看。六行表格即使命中对象数提示，只要读者能沿共用表头逐行对读，就记作多报。另查字号、对比度和正文容量，复测结果没有签收或发布权限。

## 先独立看图，再运行统计

1. 选一份从未参与阈值拟合的完整讲稿，给这轮研究分配唯一的 `study_id`。在 `source` 写明标题、来源、版本或日期，以及为何可作留出样本。保存原始 PPTX。样页包和挑选的页段不能代表全稿。
2. 用真实宿主一次导出同尺寸的全部 16∶9 PNG。保留 `qa_report.json`、`pages/slide_01.png` 等原图，以及宿主导出目录内的 `qa_input_*.pptx` 快照（若有）。下面的命令从仓库根目录执行，`study` 是本次复测的独立目录。

```powershell
.\.venv\Scripts\python.exe scripts\render_qa.py "study\talk.pptx" --out-dir "study\render" --renderer wps --json
```

3. 让未参与制页与调参的审查者只看按原页编号的实图，先记录每页的 `judgment` 和 `feedback`。写出读到或读漏的具体位置，隐藏原生统计、阈值、历史结论和作者解释。多名审查者分开记录。保存原始判断后再与计数对照。
4. 每页只选 `crowded`（拥挤）、`readable_table`（能按行对读的表格）或 `readable`（其他可读页）。样本至少含一页拥挤内容和一页正常表格。缺一种就另找符合条件的样本，保留原判断。

## 输入与证据

下面仅示意两页讲稿的输入结构。替换所有尖括号内容，逐页填入实际观察。文件路径相对 `judgments.json`，所有 SHA-256 均为文件原始字节的小写十六进制摘要。

```json
{
  "study_id": "<本轮编号>",
  "source": "<讲稿来源、版本与留出依据>",
  "held_out": true,
  "independent": true,
  "reviewer": {"id": "<独审标识>", "kind": "agent"},
  "renderer": "wps_com",
  "package": "talk.pptx",
  "package_sha256": "<原始 PPTX 摘要>",
  "qa_report": "render/qa_report.json",
  "qa_report_sha256": "<本轮渲染报告摘要>",
  "pages": [
    {"slide_number": 1, "image": "render/pages/slide_01.png", "image_sha256": "<第一页摘要>",
     "judgment": "crowded", "feedback": "<具体位置与阅读困难>"},
    {"slide_number": 2, "image": "render/pages/slide_02.png", "image_sha256": "<第二页摘要>",
     "judgment": "readable_table", "feedback": "<哪些行能与哪些表头对读>"}
  ]
}
```

- `held_out` 和 `independent` 是采集者声明。独立代理用 `kind=agent`，结果中 `human_attested=false`。仅当人类审查者提供了实际声明时，才可写 `kind=human`，并在 `reviewer.attestation` 保存原文。程序能核对字段和摘要，无法认证身份或排除私下见过提示。
- `renderer` 支持 `powerpoint_com`、`wps_com`、`libreoffice_fallback` 及对应的 CLI 短名。报告和摘要成对给出时，程序按报告版本校验 QA 契约，核对渲染时间、宿主、PPTX 路径与摘要、原页顺序、PNG 路径、尺寸和摘要。自定义导出目录中的包快照必须与原稿逐字节一致。`host_evidence=matched_qa_report` 仅说明文件与该 `render_id` 的报告一致，仍需保留真实宿主的运行记录。省略这对字段时仍检查包和图片，但只记录 `declared_only`，不能充当真机复核记录。
- `pages` 严格按完整包的第 1 到第 N 页排列。改包、换图、空白图、错页、漏页、重号和混入盲测字段都将导致输入错误。

```powershell
.\.venv\Scripts\python.exe scripts\density_holdout.py "study\judgments.json" --output "study\report.json" --json
```

## 对照原页

`summary.any_signal` 统计任一单项命中，`summary.combined` 统计三项同时命中。两者都直接使用 [density.py](../scripts/density.py) 的 `live_talk` 结果。`pages[].native` 保留原生文字对象数、非空白字符数、小于 12 pt 的片段数、字号未解析的片段数和触发项。`pages[].feedback` 保留独审原话。

| 独审判断 | 有提示 | 无提示 |
| --- | --- | --- |
| 拥挤 | `hit` 命中 | `missed` 漏报 |
| 可对读的表格或其他可读页 | `false_positive` 多报 | `true_negative` 正确排除 |

每格同时给出 `count` 与原页号 `slides`。退出码 0 仅表示统计已生成，输入或写入失败返回 2。读者分组、定位正确率、限制漏读和答题时间另交 [reader_trial.py](../scripts/reader_trial.py)。旧样本命中率不设上线门槛。复核具体争议时，用 `judgments_sha256` 找到当时的判断文件，再按该页 `image_sha256` 取回审查者看到的那张图。

## 2026-12-28 独立复测

《交付值班课》取材于提交 `39cd373` 中的六份新版操作指南，覆盖来源编号、分槽换图、缓存刷新、版本迁移、成对发布和模板核查。制定密度规则时还没有这份讲稿。复测前核对了从 `175b0c2` 到 `39cd373` 的密度脚本，内容相同。没有用此次结果调整阈值。

WPS COM 将六页原生包输出为 1920 × 1080 图片，渲染编号为 `8f8a1a2c99fc4af0aff16849c3f6b377`。独立阅图代理 reading50 只看到联系表和单页图，先提交逐页判断，随后再与原生统计配对。未采集真人反馈，不纳入读者盲测。

| 原页 | 文字对象 | 非空白字符 | 独立阅图发现 | 命中任一提示 | 三项同时满足 |
| --- | ---: | ---: | --- | --- | --- |
| 1 | 8 | 135 | 可读，恢复后仍需重新签收的条件清楚 | 正确排除 | 正确排除 |
| 2 | 32 | 167 | 可读表格，六行交替底色使四列可横向追读 | 多报 | 正确排除 |
| 3 | 33 | 573 | 拥挤，两栏六段中换图例外难找 | 命中 | 漏报 |
| 4 | 12 | 143 | 可读表格，第二行的附加条件可见 | 正确排除 | 正确排除 |
| 5 | 18 | 617 | 拥挤，十五行连续记录易漏掉后半句 | 命中 | 漏报 |
| 6 | 13 | 120 | 可读，缺失项与下一步一一对应 | 正确排除 | 正确排除 |

六页均没有不足 12 pt 的文字片段。按任一提示复查，命中 2 页、多报 1 页、漏报 0 页。只看组合提示则命中 0 页、多报 0 页、漏报 2 页。复测保留原读图判断和两套统计，不能据此自动拒签。独立资料见本地 T21-density 目录的 talk.json、talk.pptx、projection/、judgments.json 和 result.json。

- 讲稿包 SHA-256 为 `de0b263b2b62053f02e4ee85c991ab2be53fa1b13f71e35c3fbd009ff2d00cbc`。
- 逐页读图记录 SHA-256 为 `d814949203a6515aed4fb95a4e8a141de49181bd9893798f9a61e9f8b837ebc2`。
