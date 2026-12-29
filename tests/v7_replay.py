"""Read-only replay for V7 tests. See docs/V70_ACCEPTANCE.md."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches


BASELINE = "6dc26fc4eeb82f1f61c2cf69ee6304be270e0f2ff6a8d7cf9b583deadb8c9d7a"


def _snapshot(root):
    stable, complete = sha256(), sha256()
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        if path.is_file():
            name = path.relative_to(root).as_posix().encode()
            record = name + b"\0" + sha256(path.read_bytes()).digest()
            complete.update(record)
            if not path.name.startswith("~$"):
                stable.update(record)
    return stable.hexdigest(), complete.hexdigest()


def _synthetic(root):
    slides = root / "04_slides"
    slides.mkdir(parents=True)
    (root / "06_output").mkdir()
    spec = (Path(__file__).parent / "fixtures/v7/spec.json").read_bytes()
    (root / "03_spec.json").write_bytes(spec)
    presentation = Presentation()
    for page in json.loads(spec)["slides"]:
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        paths = ""
        if page["slide_number"] == 2:
            run = slide.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text_frame.paragraphs[0].add_run()
            run.text = "ABC"
            run.font.name = "Ragnorth ExtLt"
            run.font.bold = True
            paths = "".join(f'<path d="M50 50 L{x} {y} L55 55 Z"/>'
                            for x, y in [(50, 10), (90, 50), (50, 90), (10, 50)])
        (slides / page["output_svg"]).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">{paths}</svg>',
            encoding="utf-8")
    presentation.save(root / "06_output/deck.pptx")


@contextmanager
def replay(tmp_path):
    """Yield labelled input roots. All analyzer outputs must go outside these roots."""
    if "PPT_V7_REPLAY" in os.environ and not os.getenv("CI"):
        root = Path(os.environ["PPT_V7_REPLAY"])
        if not root.is_absolute() or root.name != "round 6.9 ppt test Astra" or not root.is_dir():
            raise ValueError("PPT_V7_REPLAY must point to the absolute Astra deck directory")
        before = _snapshot(root)
        if before[0] != BASELINE:
            raise ValueError(f"Unexpected Astra baseline: {before[0]}")
        rounds = {"T1": root / "revision_01/before", "T2": root}
    else:
        root = tmp_path / "synthetic"
        _synthetic(root)
        before = _snapshot(root)
        rounds = {"CI": root}
    try:
        yield rounds
    finally:
        if _snapshot(root) != before:
            raise AssertionError("Replay inputs changed")
