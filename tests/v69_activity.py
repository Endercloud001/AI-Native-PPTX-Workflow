"""Positive controls for R11 collection. No live provider, network or user project."""
from collections import Counter
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import fetch_media, generate_assets, ingest, template_layout

ACTIONS = {ingest.ingest_sources.__code__: "ingest",
           ingest.fetch_url_source.__code__: "fetch",
           fetch_media._download.__code__: "fetch",
           generate_assets.OpenAICompatibleProvider.generate.__code__: "generate",
           generate_assets.GeminiProvider.generate.__code__: "generate",
           template_layout.calibrate.__code__: "calibrate"}


def collect(fn):
    calls = Counter()

    def observe(frame, event, arg):
        if event == "call" and (action := ACTIONS.get(frame.f_code)):
            if action == "calibrate" and frame.f_back.f_code is template_layout.verify_calibration.__code__:
                return
            calls[action] += 1

    previous = sys.getprofile()
    try:
        sys.setprofile(observe)
        fn()
    finally:
        sys.setprofile(previous)
    return calls


def failed_fetch():
    import requests
    with patch.object(requests, "get", side_effect=requests.Timeout):
        try:
            fetch_media._download("https://fixture.invalid/photo", 1)
        except fetch_media.FetchMediaError:
            return
    raise AssertionError("Expected a failed fetch")


def controls():
    with TemporaryDirectory() as temp:
        deck = Path(temp).resolve()
        raw = deck/"00_raw"
        raw.mkdir()
        (raw/"input.md").write_text("fixture", "utf8")
        ingest.ingest_sources([raw], deck_dir=deck)
        failed_fetch()
        try:
            generate_assets.OpenAICompatibleProvider(api_key=None).generate("fixture", "16:9")
        except generate_assets.ProviderFailure:
            pass
        layout = dict(layout_id="main", template_layout_ref="layouts/main.svg")
        with (patch.object(template_layout, "_template", return_value=deck),
              patch.object(template_layout, "_page", return_value=({"template_id": "fixture"}, {})),
              patch.object(template_layout, "_validate")):
            sample = template_layout.calibrate(deck, "fixture", layout)
            template_layout.verify_calibration(deck, sample)


def aggregate(expected, events):
    if set(events) != set(expected):
        return {"coverage": "missing"}
    return {"coverage": "complete", "calls": sum(map(Counter, events.values()), Counter())}


if __name__ == "__main__":
    if "--child" in sys.argv:
        print(json.dumps(collect(failed_fetch)))
    else:
        parent = collect(controls)
        assert parent == dict(ingest=1, fetch=1, generate=1, calibrate=1)
        child = json.loads(subprocess.check_output([sys.executable, "-B", __file__, "--child"], timeout=30))
        assert child == {"fetch": 1}
        expected = {"control", "failed-child"}
        assert aggregate(expected, {"control": parent}) == {"coverage": "missing"}
        print(json.dumps(aggregate(expected, {"control": parent, "failed-child": child})))
