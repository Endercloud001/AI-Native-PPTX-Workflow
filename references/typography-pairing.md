# 字体配套与 Gate 1 样条

封面可用 Aa之云体，正文用思源黑体，命令用 Cascadia Mono。把 Ragnorth ExtLt 留给封面或章首的短展示词，建议不超过 18 字符，保持原字重。先让读者分辨 UTC 和 UCC，再决定是否保留花体。

| 用途 | 古典航海、人文 | 现代科技、工业 |
| --- | --- | --- |
| 展示 | Aa之云体、Ragnorth ExtLt | 思源黑体 Heavy、Segoe UI Bold |
| 标题 | Aa之云体、Georgia | 思源黑体、Segoe UI |
| 正文、卡片、表格 | 思源黑体、Segoe UI 或思源宋体、Georgia | 思源黑体、Segoe UI |
| 命令 | Cascadia Mono 或 Consolas | Cascadia Code 或 Consolas |

## Gate 1

用户要求正文或全部英文用展示字体时，把原话放在大纲 `visual_strategy.principles`，或显示大纲时传入原话。审批后才追加的要求须重新展示。

```powershell
.\.venv\Scripts\python.exe -B scripts/approvals.py show-1 decks/example --font-request '全部英文用 Ragnorth ExtLt'
```

1.3 的 `show-1` 同时检查主题、设计原则和传入的指令。遇到可识别的风险要求，向用户展示 `font_risk.sample` 指向的本地 SVG、提示和大纲差异。上下两行对照 UTC、ANTIGRAVITY、Teamwork 和 /run-workflow。样条依赖查看端已安装的字体，缺字面时先确认实际显示效果。

普通同意无法确认风险。用户决定坚持时，原话须为“明知风险仍强制使用，同意大纲”，按项目证据模式记录。确认只针对大纲，后续正文、命令与伪粗体仍须通过硬检查。若改用推荐配套，修订设计原则并重新显示大纲。

## 1.3 主题

原有 heading、body、mono 保留。按需增加六个字符串，省略时沿用旧槽位。示例为 `theme.fonts` 对象。

```json
{
  "heading": "Aa之云体",
  "body": "思源黑体",
  "mono": "Cascadia Mono",
  "display_cjk": "Aa之云体",
  "display_latin": "Ragnorth ExtLt",
  "heading_cjk": "Aa之云体",
  "heading_latin": "Georgia",
  "body_cjk": "思源黑体",
  "body_latin": "Segoe UI"
}
```

标题和正文分槽用于版式测量及原生主题，混合文本的单字体测量优先 CJK。展示槽供作者显式指定 SVG 字体。标明 `data-text-role="title"`，正文缺省按 body 检查。入库时查看 brand.json 的 `font_classification_warnings`，即使花体频次第二也不会选为正文。

## 检查与回放

- `DISPLAY_FONT_IN_BODY_ERROR` 阻断正文、坐标标签、必要限定语、等宽槽和命令中的展示体或极细体。
- `FAUX_BOLD_ON_LIGHT_FONT_ERROR` 阻断极细字面强加 600 及以上字重或原生粗体。按名称表别名聚合 OS/2 字重，缺乏本机记录时用 Thin、Light、ExtLt 等名称线索。变体轴和自定义 CSS 类须另行核实。
- `FONT_CONFLICT_SLIDE_WARNING` 标记同页衬线、无衬线与展示花体混杂，或同一分组的多个中文字族。等宽代码不计入三类。SVG 和原生形状以最近分组近似卡片，未分组的卡片只能判断整页。
- `MISSING_FONT_FACE_WARNING` 提示本机缺字体或缺请求的粗体字面。无系统清单时不推断未安装。新警示见 validate 输出和原生包审计，旧 QA 报告的固定枚举保持不变。

依照 [验收记录的回放说明](../docs/V70_ACCEPTANCE.md#只读回放) 设置回放目录和环境变量，将测试路径换为 `tests/test_v701_fonts.py`。独立真值为 T1 无 Ragnorth ExtLt 加粗，T2 的 72 段全部加粗。实测 SVG 和 PPTX 各检出 72 处，mono 阻断。P14、P16 都有整页三族冲突，P16 另有四个同卡中文双族警示。P14 分组中的英文与数字都用 Ragnorth ExtLt，Aa之云体位于组外标题，不能据此断言每张卡有三族。
