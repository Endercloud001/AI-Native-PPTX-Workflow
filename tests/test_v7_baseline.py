import json
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from pathlib import Path

import pytest

from scripts import contract_versions, validate


@pytest.mark.parametrize("version", ["1.0", "1.1", "1.2", "1.3"])
def test_pre_v7_spec_readback(tmp_path, version, monkeypatch):
    monkeypatch.setenv("PPT_DISABLE_13_WRITES", "1")
    spec = json.loads((Path(__file__).parent / "fixtures/v7/spec.json").read_bytes())
    spec["schema_version"] = version
    path = tmp_path / "03_spec.json"
    original = json.dumps(spec).encode()
    path.write_bytes(original)
    assert contract_versions.project_version(tmp_path) == version
    data, issues = validate.load_spec(path)
    if version == "1.0":
        assert [issue.code for issue in issues] == ["LEGACY_READ_ONLY"]
    else:
        assert not issues
        assert data == spec
    assert path.read_bytes() == original


def test_replay_inputs(tmp_path):
    from v7_replay import replay

    with replay(tmp_path) as rounds:
        for label, deck in rounds.items():
            spec = json.loads((deck / "03_spec.json").read_bytes())
            clicks, bold, runs, triangles = [], 0, 0, 0
            with ZipFile(deck / "06_output/deck.pptx") as package:
                for slide in spec["slides"]:
                    n = slide["slide_number"]
                    xml = ET.fromstring(package.read(f"ppt/slides/slide{n}.xml"))
                    clicks.append(len(xml.findall(".//{*}cTn[@nodeType='clickEffect']")))
                    for run in xml.findall(".//{*}r"):
                        text = run.findtext("{*}t", "").strip()
                        props = run.find("{*}rPr")
                        if not text or props is None:
                            continue
                        ea, latin = props.find("{*}ea"), props.find("{*}latin")
                        face = ea if ea is not None and re.search(r"[\u4e00-\u9fff]", text) else latin
                        if face is not None and face.get("typeface") == "Ragnorth ExtLt":
                            runs += 1
                            bold += props.get("b") in ("1", "true")
                    svg = ET.parse(deck / "04_slides" / slide["output_svg"])
                    triangles += sum(bool(re.fullmatch(r"M[\d.]+ [\d.]+(?: L[\d.]+ [\d.]+){2} Z",
                                                      " ".join(p.get("d", "").split())))
                                     for p in svg.findall(".//{*}path"))
            assert (clicks, bold, runs, triangles) == {
                "CI": ([0, 0, 0], 1, 1, 4),
                "T1": ([0, 0, 1, 4, 1, 0, 1, 1, 1, 0, 2, 1, 1, 1, 0, 1, 1, 1], 0, 0, 56),
                "T2": ([0, 0, 4, 5, 3, 0, 3, 1, 3, 0, 3, 2, 2, 4, 0, 4, 3, 1], 72, 72, 56),
            }[label]
