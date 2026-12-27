# 1.2 正式升级的开放条件

默认契约仍为 1.1。只有项目明确写入 1.2 才使用本目录中的三份契约。缺少正式的 `contracts/v1.2/release.json` 时，生产写操作返回退出码 2、`closed` 和 #46 原因。预览只读。

## 登记顺序

1. 用已有的 1.1 发布记录核对其工具提交和三份冻结契约。保留 `contracts/v1.1/` 原件，禁止用新记录覆盖它。
2. 将候选工具和 1.2 三份契约一起提交。用 `git rev-parse HEAD` 取得候选提交的 40 位版本号。在隔离副本完成迁移、两次真人批准、样稿与全稿实机独审和复看、故障注入、回退及回归测试。修改候选工具后重新验证。
3. 验收通过后，在候选提交的后续提交中首次登记 `contracts/v1.2/release.json`。文件只包含下表字段。保留完整 Git 历史，登记后不改写记录。

| 字段 | 要求 |
| --- | --- |
| `schema_version` | 字符串 `1.2` |
| `tool_revision` | 已验收的 1.2 候选提交，不能填后续登记提交或分支名 |
| `previous_tool_revision` | 1.1 发布记录的 `tool_revision`，用于回退 |
| `status` | `passed` |
| `verification` | 下表全部 19 项，每项仅含 `status` 和非空字符串 `evidence`，逐项通过才写 `passed` |

| 验收键 | 证据内容 |
| --- | --- |
| `relocation`、`source_revision` | 搬迁前后项目、来源改版及保留的来源编号 |
| `main_slot`、`mixed_media`、`slot_refresh` | 原页及槽位、两份清单、原图和成图摘要、包内嵌图、只刷新单槽的前后差异 |
| `template_audit`、`paired_publication`、`recovery`、`rollback` | 模板证据、主包和备份、故障恢复、同批快照与匹配工具回退 |
| `batch_04`、`full_suite` | 临时项目 CLI 正反例、缺陷复现、第四批和全量测试结果 |
| `gate_1`、`gate_2` | 重置后的两次独立展示、等待和真人批准，分别记录快照编号和时间 |
| `pilot_review`、`final_review`、`final_validation` | 真实宿主、渲染编号、独审和主控复看、纠错复审、最终包与项目校验 |
| `wrong_package`、`stale_review`、`small_body` | 分别记录错包、复用旧审、正文越限被拦截的结果 |

## 执行与恢复

在仓库根目录先运行只读预览。以下写命令用于已登记、工具与契约匹配的检出版本。中断后只执行恢复命令。回退时使用本次升级返回的批次和登记的 1.1 工具版本。

```powershell
$python = ".\.venv\Scripts\python.exe"
$project = "decks\<slug>"
& $python scripts\migrate_slots.py $project --inputs proof.json --json
& $python scripts\migrate_slots.py $project --apply --inputs proof.json --json
& $python scripts\migrate_slots.py $project --recover --json
$previous = (Get-Content -Raw -Encoding UTF8 contracts\v1.1\release.json | ConvertFrom-Json).tool_revision
& $python scripts\migrate_slots.py $project --rollback "<batch_id>" --tool-version $previous --json
```

本地原图已能复验且无须补充模型时可省略 `--inputs proof.json`。开发演练仅对隔离副本加 `--development`，恢复和回退沿用相同模式。演练批次记录 `development`，生产批次记录实际提交，两者不能交叉恢复。

若出现 `*.pptx.publish.json`，先用 `publish_pair.py recover` 恢复对应文件对。升级或回退后两门均重置，旧 QA 仅保存在批次历史中供追溯，新报告为 `pending_visual_review`。
