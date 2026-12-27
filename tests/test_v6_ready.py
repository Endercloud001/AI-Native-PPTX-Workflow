from copy import deepcopy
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
