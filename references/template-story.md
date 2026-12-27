# 四段导航和预测实验

1.3 的目录、四段导航和实验双栏共用三项 [门 1 职责](duties-gate1.md)。自制六页夹具的预选样页为 1、2、6，分别覆盖三个来源。整稿另有第 3 至 5 页。每页先用获批正文和指定字体完成 [实测与选版](layout-decision.md)，三张样页不会替其余三张导航页兑现职责。

## 按原页生成

在项目已选版且通过门 1 后，用下列入口逐张生成。脚本保留已有编辑，遇到不同内容会停下。生成非样页仍需检查门 2 回执。命令中的项目名换成当前目标。

```powershell
$py = ".\.venv\Scripts\python.exe"
$d = "decks\demo"
& $py scripts\template_skeleton.py $d --slide 1 --json
& $py scripts\template_story.py $d --slide 2 --json
& $py scripts\template_story.py $d --slide 6 --json
```

- **导航**采用 `navigation» 阅读任务与同名 `layout_pattern»。按同一职责的四个原页顺序，当前章从 1 到 4，已完成章从 0 到 3。四个正文槽与目录中的四个章名一致。保留原版四段横条的位置和宽度，使用独立可编辑的当前章、已完成数和章名。旧数字、旧章名与 COMPLETED 不从原图搬入。
- **实验**采用 `prediction» 阅读任务与同名 `layout_pattern»。标题是问句，前四个正文槽分别放两项共同条件和两组实验条件，顺序与 `must_show» 一致。末两槽承载 `prediction_answers» 中的结果和结论。两个原生文本框同属 `result-reveal» 组，指定 `entrance_appear» 与 `on-click»，全局默认动画为 `none»。
- **改编**保留原版 341 和 800 像素宽的双栏及顶部对齐。原件两张位图带有旧字，重建为独立原生矩形。仅保留逐项登记的无字纹理。模板审计记录实际图片摘要，结构是否履约仍按独审看图和原版对照判定。

## 核对包和放映记录

```powershell
& $py scripts\template_story.py $d --package "$d\06_output\pilot.pptx" --pages 1 2 6 --json
& $py scripts\template_story.py $d --package "$d\06_output\deck.pptx" --json
& $py scripts\template_story.py $d --package "$d\06_output\deck.pptx" --playback "$d\05_qa\story-playback.json" --json
```

`--pages» 按真实包内顺序列原页。检查项包含原生章名、进度文字、色条、面板几何、纹理、原生组成员、点击触发器和动画目标。`native_click» 只证明包内设置。仅有终态图时 `host_timing» 保持 `unverified»。

放映时保存同一场次的首帧和一次点击后的揭示帧。记录采用下列结构，摘要替换为本次文件的 SHA-256。路径从目标项目根目录计算，毫秒值使用同一单调时钟。

```json
{
  "host": "WPS",
  "pptx_sha256": "<实际包摘要>",
  "slide_number": 6,
  "first": {"path": "05_qa/first.png", "sha256": "<首帧摘要>", "ms": 100},
  "click_ms": 1200,
  "revealed": {"path": "05_qa/revealed.png", "sha256": "<揭示帧摘要>", "ms": 1500}
}
```

支持 WPS、PowerPoint 和 LibreOffice。相同画面、不同尺寸、错包、错页、错时或换图会被拒绝。检查通过只记为 `reported_not_verified»。独审必须打开两图，确认首帧仅有问句和条件，点击后结果与结论一起出现。

## 自制反例复跑

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_v6_story.py -q
```

测试使用隔离事件和真实原生转换。自动审查夹具的观察与渲染仅验证流程。设当前测试进程 `V6_TEST_HOST=1» 后调用 `test_pilot_real_native_reveal_and_columns»，在该测试目录的 `.tmp/bitmap-comparison/view/pages» 留下两张真实宿主输出。打开 `slide_01.png»，看两块面板右下角烙入的 POWERPOINT SHOWCASE。再打开 `slide_02.png»，核对两处旧字消失、纹理仍在且两栏顶部对齐。
