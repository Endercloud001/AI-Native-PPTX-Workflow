"""Render paired visual controls without changing any production slide."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
from scripts.render_qa import render_qa
from scripts.project_lock import exclusive


def controls(out):
    out.mkdir(parents=True, exist_ok=False)
    slides = []
    for i, (arrow, ink, orphan) in enumerate([
            (435, "#14354B", False), (365, "#14354B", False),
            (435, "#EDF1F1", False), (435, "#14354B", True)], 1):
        title = "闰日仍然失败，下一步怎么办？"
        text = "将日期钳制到目标月末，再提交复测"
        tail = ""
        if orphan:
            text = text[:-1]
            tail = '<text x="115" y="405" font-size="34" fill="#14354B">测</text>'
        slide = out / f"sample_{i}.svg"
        slide.write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
<rect width="1280" height="720" fill="#ffffff"/>
<text x="110" y="150" font-size="50" font-weight="bold" fill="#14354B">{title}</text>
<text x="115" y="268" font-size="28" fill="#15686A">UTC 修正后，2 月 29 日仍超出目标月份</text>
<text x="115" y="365" font-size="34" fill="#14354B">{text}</text>{tail}
<path d="M 620 {arrow-16} h 320 v -15 l 42 23 -42 23 v -15 h -320 z" fill="#147E82"/>
<text x="115" y="555" font-size="30" fill="{ink}">无法运行测试时，停止提交并记录失败原因。</text>
</svg>''', "utf8")
        slides.append(slide)
    path = out / "sample.pptx"
    convert_svgs_to_native_pptx(slides, path, resource_root=out)
    render_qa(path, renderer="wps", width=1280, height=720)


if __name__ == "__main__":
    with exclusive(Path.home()/".cache/ppt-workflow/desktop.lock", operation="controls", timeout=1800):
        name = sys.argv[1]
        if not name.isidentifier():
            raise ValueError("Expected fixture directory name")
        controls(ROOT / ".cache" / name)
