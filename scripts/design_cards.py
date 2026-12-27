"""Optional author-only prompts. No effect on approval or review evidence."""
CARDS = {
    "hierarchy": ("中文主次", "产量增加 18% 放在首行，下一行标注同面积、同月份。",
                  "18%、月份和出处同样粗大，限定条件挤出框。",
                  "投影时先读到哪个数？限定条件还在同一个视区吗？"),
    "comparison": ("比较与符号追踪", "连续三页蓝圈始终代表同一个氧原子，产量另用带单位的柱。",
                   "第三页把蓝圈改作净产量，沿用前两页图例。",
                   "遮住说明后，对照前后页能否逐一追到同一对象？"),
    "prediction": ("预测与揭示", "首帧只有两组条件和问题，点击后同步出现结果和结论。",
                   "问题旁的箭头和标题已经写出正确组别。",
                   "分别看首帧、第一次点击与揭示画面，哪一步首次给出答案？"),
}


def advice(pages, signals):
    seen, cards = set(), []
    if not set(signals) <= {str(p["slide_number"]) for p in pages}:
        raise ValueError("Design signal outside assigned pages")
    for page in pages:
        n = page["slide_number"]
        key = signals.get(str(n))
        if not key:
            continue
        if key in ("overflow", "legend_changed", "subject_cropped"):
            cards.append(dict(slide=n, review="coordinator_reflow", reason=key))
            continue
        if key not in CARDS:
            raise ValueError(f"Unknown design signal {key}")
        if key in seen:
            continue
        seen.add(key)
        trigger, example, counterexample, check = CARDS[key]
        title = "question" if page["action_title"].strip().endswith(("?", "？")) else "statement"
        cards.append(dict(slide=n, trigger=trigger, title=title, example=example,
                          counterexample=counterexample, check=check, review="internal"))
    return cards
