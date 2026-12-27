from test_validate import outline, spec
import pytest
from scripts import handoff, approvals as a
from test_v6_build import candidate, upstream


def task():
    return dict(task_id="demo", coordinator="owner", roles=[
        dict(role="art_director", id="owner", pages=[1], writes=["04_slides/slide_01.svg"], interval=[0, 8]),
        dict(role="art_director", id="b", pages=[2], writes=["04_slides/slide_02.svg"], interval=[4, 10])])


def test_serial_and_parallel(candidate):
    record = task()
    one = handoff.assign(candidate, record)
    assert one["elapsed"] == 10 and one["overlap"] == 4
    assert one["review"] == "pending" and not one["can_sign_off"]
    record["roles"][1].update(id="owner", interval=[8, 14])
    other = handoff.assign(candidate, record, one["id"])
    assert other["elapsed"] == 14 and other["overlap"] == 0 and other["attempt"] == 2
    assert handoff.resume(candidate, other["id"])["owners"] == {"1": "owner", "2": "owner"}
    with pytest.raises(ValueError):
        handoff.resume(candidate, one["id"])
    anchor = candidate / "01_sources/KEY_FACTS_ANCHOR.md"
    anchor.write_text("replacement")
    with pytest.raises(ValueError):
        handoff.resume(candidate, other["id"])
    anchor.unlink()
    with pytest.raises((ValueError, OSError)):
        handoff.assign(candidate, record, other["id"])


@pytest.mark.parametrize("change", [dict(pages=[1]), dict(pages=[3]), dict(writes=["03_spec.json"]),
                                    dict(id="owner"), dict(role="critic")])
def test_bad_assignment(candidate, change):
    record = task()
    record["roles"][1].update(change)
    with pytest.raises(ValueError):
        handoff.assign(candidate, record)

def test_declared_manual_cannot_replace_measured_toc(tmp_path, outline, spec, upstream, capsys):
    from test_v6_template_measure import make_toc
    (tmp_path / "01_sources").mkdir()
    (tmp_path / "01_sources/KEY_FACTS_ANCHOR.md").write_text("Synthetic")
    spec["pilot_slides"] = [1, 2]
    deck = make_toc(tmp_path, outline, spec, upstream, capsys)
    sp = deck / "03_spec.json"
    doc = a.read(sp)
    doc["slides"][1]["layout_decision"] = dict(mode="manual", layout_id="15", reason="跳过实测")
    a.atomic(sp, doc)
    with pytest.raises(ValueError, match="measurement"):
        record = task()
        for person in record["roles"]:
            person["writes"] = ["04_slides/" + doc["slides"][person["pages"][0]-1]["output_svg"]]
        handoff.assign(deck, record)
