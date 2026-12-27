"""Warm-cache instrumentation for synthetic pytest batches only."""
from collections import Counter
from pathlib import Path
from time import perf_counter_ns as clock
from unittest.mock import patch

from scripts import render_qa


def measure(deck, args, label):
    counts = Counter()
    elapsed = size = 0

    def meter(method):
        def read(path, *values, **options):
            nonlocal elapsed, size
            start = clock()
            data = method(path, *values, **options)
            duration = clock()-start
            if path.is_relative_to(deck):
                elapsed += duration
                size += len(data) if isinstance(data, bytes) else path.stat().st_size
                counts[path] += 1
            return data
        return read

    with patch.object(Path, "read_bytes", meter(Path.read_bytes)), patch.object(Path, "read_text", meter(Path.read_text)):
        start = clock()
        result = render_qa.record_visual_review(deck, **args)
        wall = clock()-start
    assert result["purpose"] == "pilot" and result["render_id"] == args["render_id"]
    return dict(label=label, bytes=size, wall_ns=wall, read_ns=elapsed, paths=len(counts),
                repeat_reads=sum(counts.values())-len(counts))


def paired(deck, args):
    # A/A control. Both labels retain the full original read path and commit-time recheck.
    return dict(metric="wall_ns", cache="warm", renderer="fixture", packet=args["render_id"],
                pairs=[[measure(deck, args, label) for label in (("A","B") if i%2==0 else ("B","A"))]
                       for i in range(5)], speedup_proven=False)
