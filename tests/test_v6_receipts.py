from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
from scripts import approvals as a
from test_v6_events import upstream, gate, project, outline, spec


@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize("fault", ["approval.json", "02_outline.json", "current.json", "intent.json"])
def test_recover_receipt(gate, upstream, monkeypatch, number, fault):
    deck, shown = gate
    if number == 2:
        # Exercise the same publisher with an independent archived pilot at the host boundary.
        root = deck / "06_output/review/gate2"
        token = shown["snapshot"]
        archive = a.read(root.parent / "gate1" / token / "shown.json")
        a.atomic(root / token / "shown.json", archive)
        a.atomic(root / "current.json", dict(snapshot=token, sha256=a.digest(archive)))
        from scripts.trusted_events import presentation
        shown["binding"] = presentation(deck, 2, archive)
        monkeypatch.setattr(a, "gate2_record", lambda *args, **kw: archive)
        if fault == "02_outline.json":
            fault = "03_spec.json"
    upstream(deck, "decision", "e", shown["binding"], "同意")
    args = SimpleNamespace(action=f"approve-{number}", snapshot=shown["snapshot"], event="e")
    root = deck / f"06_output/review/gate{number}"
    original = a.atomic
    def crash(path, data):
        original(path, data)
        if path.name == fault:
            raise InterruptedError()
    with monkeypatch.context() as m:
        m.setattr(a, "atomic", crash)
        with pytest.raises(InterruptedError):
            a.submit(deck, args, number)
    with ThreadPoolExecutor(max_workers=3) as pool:
        receipts = list(pool.map(lambda _: a.submit(deck, args, number), range(3)))
    assert receipts[0] == receipts[1] == receipts[2] == a.read(root / args.snapshot / "approval.json")
    assert a.submit(deck, args, number) == receipts[0]
    if number == 1:
        assert a.gate1_record(deck, a.read(deck / "02_outline.json")) == receipts[0]


def test_conflict_or_lost_receipt(gate, upstream):
    deck, shown = gate
    upstream(deck, "decision", "e", shown["binding"], "同意")
    args = SimpleNamespace(action="approve-1", snapshot=shown["snapshot"], event="e")
    record = a.submit(deck, args, 1)
    upstream(deck, "decision", "no", shown["binding"], "不通过")
    args.event = "no"
    with pytest.raises(ValueError):
        a.submit(deck, args, 1)
    with pytest.raises(ValueError):
        a.gate1_record(deck, a.read(deck / "02_outline.json"))
    path = deck / "06_output/review/gate1" / args.snapshot / "approval.json"
    assert a.read(path) == record
    path.unlink()
    args.event = "e"
    with pytest.raises(ValueError):
        a.submit(deck, args, 1)
    assert not path.exists()


@pytest.mark.parametrize("name", ["shown.json", "current.json"])
def test_unreturned_archive_never_approves(gate, upstream, monkeypatch, name):
    deck, shown = gate
    original = a.atomic
    def crash(path, data):
        original(path, data)
        if path.name == name:
            raise InterruptedError()
    with monkeypatch.context() as m:
        m.setattr(a, "atomic", crash)
        with pytest.raises(InterruptedError):
            a.present(deck, SimpleNamespace(action="show-1"), 1)
    retry = a.present(deck, SimpleNamespace(action="show-1"), 1)
    assert retry["snapshot"] != shown["snapshot"]
    assert not a.read(deck / "02_outline.json")["approved_by_user"]


def test_missing_pointer_and_flag_use_committed_receipt(gate, upstream):
    deck, shown = gate
    upstream(deck, "decision", "one", shown["binding"], "通过")
    args = SimpleNamespace(snapshot=shown["snapshot"], event="one")
    receipt = a.submit(deck, args, 1)
    op = deck / "02_outline.json"
    a.atomic(op, dict(a.read(op), approved_by_user=False))
    (deck / "06_output/review/gate1/current.json").unlink()
    assert a.submit(deck, args, 1) == receipt == a.gate1_record(deck, a.read(op))
