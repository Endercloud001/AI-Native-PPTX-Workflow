"""Compare single and grouped original-page exports on an installed desktop host."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.comparison_evidence import render_original, render_originals
from scripts.project_io import file_digest


def compare(sources):
    with TemporaryDirectory() as tmp:
        deck = Path(tmp).resolve()
        targets = [deck / f"{i}.png" for i in range(len(sources))]
        start = perf_counter()
        engines = [render_original(deck, source, target)
                   for source, target in zip(sources, targets, strict=True)]
        single = perf_counter() - start
        expected = [file_digest(p) for p in targets]
        for p in targets:
            p.unlink()
        start = perf_counter()
        grouped = render_originals(deck, sources, targets)
        batch = perf_counter() - start
        if engines != grouped or expected != [file_digest(p) for p in targets]:
            raise ValueError("Grouped export changed the renderer, order or PNG bytes")
        return dict(pages=len(sources), single_s=single, batch_s=batch,
                    speedup=single / batch, engines=engines, png_sha256=expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, nargs="+")
    print(json.dumps(compare([p.resolve() for p in parser.parse_args().sources])))
