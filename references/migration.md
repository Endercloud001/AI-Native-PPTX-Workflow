# 1.0 项目的迁移预览与恢复

从 1.0 到 1.1 默认只读预览。只有通过真实双门联验（#37）并登记的工具版本可以写入。缺发布记录、验收不全或工具不匹配时，`--apply`、`--recover` 和 `--rollback` 均返回 2，项目保持原样。旧包即使叫 `deck.pptx`、页数与大纲相同、QA 状态为 `passed`，仍可能是全选预览。

在仓库根目录运行以下命令。第一条面向项目持有人，第二条输出供脚本读取的 JSON。

```powershell
.\.venv\Scripts\python.exe scripts\migrate_deck.py "decks\<slug>"
.\.venv\Scripts\python.exe scripts\migrate_deck.py "decks\<slug>" --json
```

## 如何看差异

| 项目文件 | 预览核对内容 | 升级后需要做的事 |
| --- | --- | --- |
| `02_outline.json` | 原页、来源、必留子断言及原文取舍 | 核对原文和锚点，重新展示大纲并取得门 1 批准 |
| `03_spec.json` | 逐页选版理由、原页内容块与子断言的对应关系 | 试排、构建、真实渲染和独审后，重新展示样页并取得门 2 批准 |
| `05_qa/qa_report.json` | 旧包用途、现有状态、当前契约新增的批次和审查字段 | 旧报告只读归档。新一轮从 `pending_visual_review` 开始 |

`contracts` 列出三个文件的现有版本、目标版本、字段变化 `changes` 和目标契约新增字段 `new_fields`。新批次的标识和图证摘要由重新构建、渲染产生，不手填。预览不打开旧报告指向的 PPTX、PNG 或外部路径。

`missing` 逐条给出原页和字段位置。路径里的数组下标从 0 开始，如 `$.slides[1].required_claims` 对应第 2 页。标为 `planned` 的字段尚待纳入目标契约。预览同时列出它们，便于提前核实。未知版本、三份契约混版、同名字段冲突或不合规的原件会出现在 `errors` 中。

## 用独立文件核对已知材料

1.0 的三份原件保持原样。可在目标项目中单独准备 `migration_inputs.json`，只填能核实的部分。以下示例假定大纲第 2 页引用 `S01`，设计规格同页有 `main-card` 内容块，原始构建记录明确写着选页预览。

```json
{
  "build_purpose": "preview",
  "pages": [
    {
      "slide_number": 2,
      "layout_decision": {
        "mode": "manual",
        "layout_id": "single_column",
        "reason": "同一列展示进度和首周仅含一组的限制"
      },
      "required_claims": [
        {
          "claim_id": "K01",
          "source_id": "S01",
          "locator": "进度 50%",
          "statement": "进度 50%",
          "numbers": ["50%"],
          "unit": "%",
          "time_range": "首周",
          "limitations": ["仅含一组"]
        }
      ],
      "blocks": [
        {
          "block_id": "main-card",
          "evidence": [
            {
              "claim_id": "K01",
              "source_id": "S01",
              "locator": "进度 50%",
              "statement": "进度 50%",
              "numbers": ["50%"],
              "unit": "%",
              "time_range": "首周",
              "limitations": ["仅含一组"]
            }
          ]
        }
      ]
    }
  ]
}
```

```powershell
.\.venv\Scripts\python.exe scripts\migrate_deck.py "decks\<slug>" --inputs "migration_inputs.json" --json
```

- `--inputs` 相对于项目目录解析。补充文件与三份契约均须位于项目内，禁止通过链接重定向。
- 构建用途只能来自可核对的记录。`pilot` 表示审样，`preview` 表示选页预览，`final` 表示正式构建。用途不明时省略 `build_purpose`。填写 `final` 不会让旧包取得签收资格。
- 按 `pages[].slide_number` 填原页，按 `blocks[].block_id` 找同页内容块。`evidence` 必须保留相应子断言的来源、数字、单位、时间范围和限定条件。已确定版式时，在对应页提供 `layout_decision`，写明选择方式 `mode`、版式编号 `layout_id` 和理由 `reason`。未知决定留空，重新试排后由主控[记录选版](layout-decision.md)。原文取舍见 [来源核对规则](source-research-contract.md) 的 `source_decisions`。

| 返回值 | 含义 |
| --- | --- |
| 0 | 预览已生成。`needs_input` 列出缺项，`preview` 表示补充字段齐备，`current` 表示三份契约已为目标版本 |
| 1 | `conflict` 表明三份契约混版，`invalid` 表明文件、路径、原页或补充信息有误 |
| 2 | 参数不受支持，或生产写入口仍关闭 |

1.0 契约与匹配工具版本记录在 [contracts/v1.0](../contracts/v1.0/README.md)。回查历史项目时保留同一批次的快照。预览不验证实际来源、授权回复、试排容量或历史图证，所有状态下 `can_apply` 和 `can_sign_off` 都是 `false`。

## 确认 1.1 工具版本

1.1 的[三份冻结契约与登记说明](../contracts/v1.1/README.md)随候选工具提交。维护者在实测后另行提交 `contracts/v1.1/release.json`。恢复旧项目时，使用**包含登记记录的发布提交或标签**，并保留实测提交的 Git 历史。直接检出记录内的 `tool_revision` 只能看到当时的候选工具，写入口仍关闭。

每次写操作先比对已提交的登记记录，再检查实测版本、脚本、转换器、依赖文件、三份入口技能和版本契约。后续仅修改文档的提交可继续使用。同一工具版本允许 Windows 与其他检出目录的 CRLF/LF 差异，项目内的备份与暂存件仍按原始字节核对。若开发目录已切换到其他工具版本，用独立目录检出对应发布版。缺 Git 历史时先补齐历史，只读预览仍可用。

## 显式应用

1. 先执行只读预览，核对每页取舍及原始构建用途。补齐证据和版式决定后，在支持迁移的发布版上显式执行应用命令。

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 scripts\migrate_deck.py "decks\<slug>" --inputs "migration_inputs.json" --apply --json
   ```

2. 应用会重新生成差异清单，核对实际来源、锚点、原页、正文、证据及版式。原 QA 的页数、原页顺序、问题计数和签收状态必须一致，PPTX、联系表和逐页图须在项目对应目录内。缺证时返回错误，不替用户补数或猜测批次。
3. 记录返回的 `batch_id`。在项目内 `.migration/<batch_id>/before/` 留存七个制作路径（从 `00_raw` 到 `06_output`）的原始快照，`schemas/` 保留两版契约，`manifest.json` 记录差异清单、工具版本和文件摘要。`stage/` 中的三份契约和附件通过复验后，才按同一批次替换原件。
4. 完成后两门回到待批，原批准、旧问题清单和签收结论只能查历史。活动 QA 的状态为 `pending_visual_review`，没有新渲染编号。按工作流先展示大纲并停下。收到明确回复后重新构建、渲染、独审和展示样稿，再次停下等待门 2 回复。对同一已完成批次重复应用返回 `current`，不重置后续的新批准。

## 中断与完整回退

有 `.migration/current.json` 记录的中断可用 `--recover` 继续。恢复逐件核对当前文件、暂存件和原始快照。若文件与任何一种已登记状态都不符，就停止，不覆盖人工修改。准备阶段尚未登记批次时原件未切换，可重新预览后再应用。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\migrate_deck.py "decks\<slug>" --recover --json
```

完整回退需同时给出本项目当前批次编号和 1.0 匹配工具的完整提交号。命令核对 `06_output/.migration-active.json` 与迁移清单，再把 1.1 输出及批准、构建、渲染记录先移至该批的 `revoked/06_output/`，其余路径随同批快照恢复。只复制另一项目的迁移目录，哪怕项目名完全相同，也不能用来回退。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\migrate_deck.py "decks\<slug>" --rollback "<batch_id>" --tool-version "8c08936eebcc9860e7bf0c8a60214e7d494a9db1" --json
```

回退工具不切换仓库版本。用对应提交的独立工具目录查看 1.0 项目。原始 QA 逐字节保存在 `before/05_qa/qa_report.json`，即使它写着 `passed`，活动副本也会清除两门批准并恢复待审状态。只有选版误报时，按[人工选版](layout-decision.md)恢复当前页，原来的两道门、批次核验与独审继续生效。
