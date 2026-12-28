"""Opt-in host benchmark. Run separately from other desktop tests with pytest -s."""
from statistics import median
from time import perf_counter

from scripts import build_pptx, render_qa, template_skeleton
from scripts.preview import preview
from scripts.project_io import atomic
from test_v6_events import upstream, outline, spec
from test_v6_skeleton import make_skeleton_toc, plain_page


def test_preview_parity(tmp_path, outline, spec, upstream, capsys):
    (tmp_path / "01_sources").mkdir(exist_ok=True)
    (tmp_path / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic fixture", encoding="utf8")
    deck = make_skeleton_toc(tmp_path, outline, spec, upstream, capsys)
    template_skeleton.generate(deck, 2)
    plain_page(deck, 1)
    svg = deck / "04_slides/slide_01.svg"
    original = svg.read_bytes()
    assert b'y="132"' in original

    def full():
        package = build_pptx.build_deck(deck, pilot=True)["pptx_path"]
        report = render_qa.render_qa(package, renderer="wps")
        return [p["png_sha256"] for p in report["pages"]]

    def incremental():
        result = preview(deck, renderer="wps")
        assert result["rebuilt"] == ([1, 2] if not results else [1])
        return [p["png_sha256"] for p in result["pages"]]

    results = []
    for i in range(4):
        svg.write_bytes(original.replace(b'y="132"', f'y="{132 + i * 5}"'.encode()))
        row = {}
        for run in ((full, incremental) if i % 2 == 0 else (incremental, full)):
            start = perf_counter()
            row[run.__name__] = run()
            row[run.__name__ + "_s"] = perf_counter() - start
        start = perf_counter()
        assert not preview(deck, renderer="wps")["rebuilt"]
        row["hit_s"] = perf_counter() - start
        assert row["full"] == row["incremental"]
        results.append(row)
    assert len({r["full"][0] for r in results}) == 4
    assert len({r["full"][1] for r in results}) == 1
    atomic(deck / "preview-benchmark.json", results)
    with capsys.disabled():
        print({k: round(median(r[k] for r in results[1:]), 3)
               for k in ("full_s", "incremental_s", "hit_s")})
