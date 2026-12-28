"""Smoke the runtime-only installation with a real host and isolated data."""
from pathlib import Path
import json
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import critic_observations, ingest, ppt_master_runtime as runtime, render_qa, template_onboard
from scripts.project_lock import exclusive
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches


def exercise(deck):
    raw = deck / "00_raw"
    raw.mkdir()
    (raw / "source.md").write_text("样本 A 比 B 多一项", "utf8")
    assert len(ingest.ingest_sources([raw], deck_dir=deck).added) == 1
    assert runtime.font_is_installed("Microsoft YaHei", runtime.get_installed_windows_fonts())
    svg = deck / "sample.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                   '<text x="60" y="100" font-size="40">样本比较</text></svg>', "utf8")
    pptx = deck / "sample.pptx"
    runtime.convert_svgs_to_native_pptx([svg], pptx, resource_root=deck)
    doc = Presentation(pptx)
    data = ChartData()
    data.categories = ["A", "B"]
    data.add_series("count", (3, 2))
    doc.slides[0].shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2),
                                  Inches(6), Inches(3), data)
    doc.save(pptx)
    assert Presentation(pptx).slides[0].shapes[-1].has_chart
    template_onboard.onboard_template(pptx, "smoke", templates_root=deck/"templates")
    report = render_qa.render_qa(pptx, width=1280, height=720)
    page, = report["pages"]
    facts = dict(slide_number=1, png_sha256=page["png_sha256"], width=1280, height=720)
    packet = dict(packet_id="fixture", context="fixture", render_id=report["render_id"],
                  approval={}, build_id=None, page_facts=[facts])
    row = dict(slide_number=1, png_sha256=page["png_sha256"], viewed_px=[1280,720],
               object="图表", location="左侧", observation="图表有两个类别", issues=[])
    item = critic_observations._inspect(deck, packet, dict(id="fixture",text=json.dumps(dict(pages=[row]))))
    assert item["status"] == "ready", item
    print(report["renderer"], item["status"])


if __name__ == "__main__":
    with exclusive(Path.home()/".cache/ppt-workflow/desktop.lock", operation="runtime", timeout=1800):
        with tempfile.TemporaryDirectory() as root:
            exercise(Path(root).resolve())
