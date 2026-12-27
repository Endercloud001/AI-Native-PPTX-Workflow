# 1.0 项目的只读迁移预览

当前只开放从 1.0 到 1.1 的差异预览。命令不写入项目，不提供 `--apply`，也不授予签收资格。旧包即使叫 `deck.pptx`、页数与大纲相同、QA 状态为 `passed`，仍可能是全选预览。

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
| 2 | 命令参数不受支持，包括尝试使用 `--apply` |

1.0 契约与匹配工具版本记录在 [contracts/v1.0](../contracts/v1.0/README.md)。回查历史项目时保留同一批次的快照。预览不验证实际来源、授权回复、试排容量或历史图证，所有状态下 `can_apply` 和 `can_sign_off` 都是 `false`。
