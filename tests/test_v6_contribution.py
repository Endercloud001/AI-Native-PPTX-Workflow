"""#72. Three independent original pages, one shared image, no private library."""
import json
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
import pytest

from scripts import template_audit, validate
from scripts.approvals import read
from scripts.ppt_master_runtime import convert_svgs_to_native_pptx
from scripts.template_preselect import _page
from test_validate import outline, spec, write


CANVAS = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
REF = "layouts/layout_02.svg"
LEGACY = "elements/decor_02_08.svg"
HASH = "elements/el_aabbcc112233.svg"
IMAGE = '<image x="8" y="8" width="12" height="12" href="../assets/mark.png"/>'
BACKGROUND = '<rect width="1280" height="720" fill="#004488"/>'


def test_inline_image_whitespace_does_not_relax_validation():
    from scripts.template_onboard import decode_inline_image
    assert decode_inline_image(" Y\r\nW\u3000J\tj ") == b"abc"
    with pytest.raises(ValueError):
        decode_inline_image("YW!Jj")


def svg(inner):
    return CANVAS + inner + "</svg>"


def save(deck, page, inner):
    return write(deck / f"04_slides/slide_{page:02}.svg", svg(inner))


def marked(brand, key, image, ref=LEGACY):
    return (f'<g data-duty-id="{key}" data-template-ref="{brand}/{Path(ref).stem}">'
            f'{image}</g>')


def picture(key, filename="mark.png", **attrs):
    extra = " ".join(f'{name}="{val}"' for name, val in attrs.items())
    return f'<image id="{key}" href="assets/{filename}" x="8" y="8" width="12" height="12" {extra}/>'


@pytest.fixture
def fusion(tmp_path, spec, outline):
    deck = tmp_path / "demo"
    assets = deck / "04_slides/assets"
    assets.mkdir(parents=True)
    duties = []
    for n, name, ref, color in [(1, "A", LEGACY, "red"), (2, "B", LEGACY, "red"), (3, "C", HASH, "blue")]:
        library = deck / "01_sources/templates" / name
        for folder in ["layouts", "elements", "assets"]:
            (library / folder).mkdir(parents=True)
        write(library / "brand.json", dict(template_name=name, canvas=spec["canvas"]))
        Image.new("RGB", (24, 24), color).save(library / "assets/mark.png")
        target = "mark.png" if n < 3 else "blue.png"
        (assets / target).write_bytes((library / "assets/mark.png").read_bytes())
        write(library / REF, svg(BACKGROUND + IMAGE + f'<text x="300" y="300">{name}</text>'))
        write(library / ref, svg(IMAGE))
        source, _ = _page(library, "02", REF)
        key = f"badge{n}"
        duties.append(dict(duty_id=key, source=source, target_slides=[n], role="element", reuse="original",
                           required=True, required_features=["保留左上角徽标"]))
        spec["slides"][n-1].update(duty_refs=[key], template_elements=[dict(duty_id=key, element_ref=ref)])
        save(deck, n, marked(name, key, picture(key, target), ref))
    save(deck, 4, '<text x="80" y="120">结束</text>')
    spec.update(schema_version="1.3")
    outline.update(schema_version="1.3", visual_strategy=dict(template_mode="template_fusion",
                                                              template_duties=duties))
    write(deck / "02_outline.json", outline)
    write(deck / "03_spec.json", spec)
    return deck


def build(deck, numbers=(1, 2, 3, 4)):
    return convert_svgs_to_native_pptx(
        [deck / f"04_slides/slide_{n:02}.svg" for n in numbers], deck / "06_output/real.pptx")


def audit(deck, **kwargs):
    from scripts.template_contribution import audit_contributions
    return audit_contributions(deck, **kwargs)


def test_originals_read_once_per_audit_and_refreshed_between_calls(fusion, monkeypatch):
    from scripts import svg_media as tc
    parsed = []
    parse = tc.read_svg

    def track(path, **kwargs):
        if path.parent.name in ("layouts", "elements"):
            parsed.append(path)
        return parse(path, **kwargs)

    monkeypatch.setattr(tc, "read_svg", track)
    assert not audit(fusion)["errors"]
    assert len(parsed) == len(set(parsed)) == 6
    write(fusion / "01_sources/templates/A" / REF, svg(BACKGROUND))
    assert any("slide 1 SOURCE" in e for e in audit(fusion)["errors"])


def test_recovery_reuses_only_unchanged_embedded_media(fusion, monkeypatch):
    import base64
    from unittest.mock import Mock
    from scripts import svg_media

    library = fusion / "01_sources/templates/A"
    image = base64.b64encode((library / "assets/mark.png").read_bytes()).decode()
    element = library / LEGACY
    write(element, svg(IMAGE.replace("../assets/mark.png", "data:image/png;base64," + image)))
    decode = Mock(wraps=svg_media.decode_inline_image)
    monkeypatch.setattr(svg_media, "decode_inline_image", decode)
    with svg_media.reuse_inline_media():
        assert not audit(fusion)["errors"]
        assert not audit(fusion)["errors"]
        assert decode.call_count == 1
        with pytest.raises(ZeroDivisionError), svg_media.reuse_inline_media():
            assert not audit(fusion)["errors"]
            raise ZeroDivisionError
        assert not audit(fusion)["errors"]
        assert decode.call_count == 2
        data = element.read_bytes()
        element.write_bytes(data.replace(image.encode(), b"x" * len(image)))
        assert audit(fusion)["errors"]
        assert decode.call_count > 2
        element.write_bytes(data)
        # An identical external href must still be resolved and checked on every read.
        (library / "assets/mark.png").write_bytes(b"changed")
        assert audit(fusion)["errors"]
    calls = decode.call_count
    from concurrent.futures import ThreadPoolExecutor
    def check(_):
        with svg_media.reuse_inline_media():
            return [svg_media.original_image_digests(element) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(a == b for a, b in pool.map(check, range(4)))
    assert decode.call_count == calls + 4
    svg_media.original_image_digests(element)
    assert decode.call_count == calls + 5


def test_concurrent_audits_do_not_share_picture_credit(fusion):
    from concurrent.futures import ThreadPoolExecutor
    package = build(fusion)
    expected = audit(fusion, package=package)
    assert not expected["errors"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(lambda _: audit(fusion, package=package), range(24)):
            assert result == expected


def test_three_sources_share_pixels_but_not_credit(fusion, capsys):
    sp = fusion / "03_spec.json"
    assert not validate.validate_spec(sp, allow_unapproved=True, check_templates=True)
    pack = build(fusion)
    assert template_audit.main([str(fusion), "--package", str(pack), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and not result["errors"]
    rows = [p["duties"][0] for p in result["pages"][:3]]
    assert [r["source"]["template_id"] for r in rows] == ["A", "B", "C"]
    assert all(r["status"] == "verified" for r in rows)
    media = [r["elements"][0]["media"][0] for r in rows]
    assert media[0]["native_sha256"] == media[1]["native_sha256"] != media[2]["native_sha256"]
    assert all(m["source_sha256"] == m["native_sha256"] for m in media)


@pytest.mark.parametrize("fault,code", [
    ("wrong_owner", "MARKER"), ("wrong_slide", "DUTY"), ("outside", "ELEMENT_REF"),
    ("unexpected", "UNDECLARED"), ("missing", "MARKER"), ("broken", "MEDIA"),
    ("wrong_image", "MEDIA"), ("wrong_original", "SOURCE"), ("repetition", "UNDECLARED"),
    ("unmarked_image", "UNDECLARED"), ("foreign_asset", "ELEMENT_REF"),
])
def test_faults_are_attributed_to_the_actual_page(fusion, fault, code):
    path = fusion / "03_spec.json"
    spec = read(path)
    page = spec["slides"][0]
    row = page["template_elements"][0]
    marker = marked("A", "badge1", picture("badge1"))
    if fault == "wrong_owner":
        marker = marker.replace("A/decor", "B/decor")
    elif fault == "wrong_slide":
        marker = marker.replace("badge1", "badge2")
    elif fault == "outside":
        row["element_ref"] = "../B/elements/decor_02_08.svg"
    elif fault == "unexpected":
        marker += '<g data-template-ref="B/decor_02_08"/>'
    elif fault == "missing":
        marker = ""
    elif fault == "broken":
        marker = marker.replace("mark.png", "missing.png")
    elif fault == "wrong_image":
        marker = marker.replace("mark.png", "blue.png")
    elif fault == "wrong_original":
        write(fusion / "01_sources/templates/A" / REF, svg(BACKGROUND))
    elif fault == "repetition":
        marker += marker
    elif fault == "unmarked_image":
        marker += picture("spare")
    elif fault == "foreign_asset":
        write(fusion / "01_sources/templates/A" / LEGACY, svg(IMAGE.replace("../assets", "../../C/assets")))
    write(path, spec)
    save(fusion, 1, marker)
    errors = audit(fusion)["errors"]
    assert any("slide 1" in error and code in error for error in errors), errors
    if fault in {"outside", "foreign_asset"}:
        assert any(e.code == "ELEMENT_REF" and e.slide_number == 1
                   for e in validate.validate_spec(path, check_templates=True, allow_unapproved=True))


@pytest.mark.parametrize("attrs,more,status,reason", [
    ('display="none"', "", "none", "HIDDEN"),
    ('opacity="0"', "", "none", "HIDDEN"),
    ("", '<rect x="6" y="6" width="24" height="24" fill="#ff2222"/>', "none", "OCCLUDED"),
    ("", '<rect x="6" y="6" width="24" height="24" opacity=".6"/>', "review", "UNCERTAIN"),
    ('clip-path="url(#clip)"', "", "review", "UNCERTAIN"),
    ('opacity=".7"', "", "review", "UNCERTAIN"),
])
def test_visibility_is_conservative(fusion, attrs, more, status, reason):
    element = marked("A", "badge1", picture("badge1")).replace("<g ", f"<g {attrs} ")
    save(fusion, 1, element + more)
    result = audit(fusion, numbers=[1])
    row, = result["pages"][0]["duties"]
    assert row["status"] == status and row["reason"] == reason
    assert not result["errors"]


def test_same_opaque_canvas_no_double_count(fusion):
    write(fusion / "01_sources/templates/A" / LEGACY, svg(BACKGROUND))
    save(fusion, 1, BACKGROUND + marked("A", "badge1", BACKGROUND) + BACKGROUND)
    row, = audit(fusion, numbers=[1])["pages"][0]["duties"]
    assert row["status"] == "none" and row["reason"] == "DUPLICATE_BASE"
    assert len(row["elements"]) == 1


def test_package_pages_and_real_relationships_are_not_interchangeable(fusion):
    pack = build(fusion, (3, 1))
    assert not audit(fusion, numbers=[3, 1], package=pack)["errors"]
    assert any("NATIVE_MEDIA" in s for s in audit(fusion, numbers=[1, 3], package=pack)["errors"])
    replacement = fusion / "06_output/changed.pptx"
    with ZipFile(pack) as source, ZipFile(replacement, "w") as changed:
        for name in source.namelist():
            raw = source.read(name)
            if name.startswith("ppt/media/"):
                raw = (fusion / "04_slides/assets/mark.png").read_bytes()
            changed.writestr(name, raw)
    errors = audit(fusion, numbers=[3, 1], package=replacement)["errors"]
    assert any("slide 3" in e and "NATIVE_MEDIA" in e for e in errors)


def test_resampling_is_replayed_from_original_bytes(fusion):
    path = fusion / "03_spec.json"
    spec = read(path)
    spec["slides"][0]["template_elements"][0]["resize_px"] = [12, 12]
    write(path, spec)
    save(fusion, 1, marked("A", "badge1", picture("badge1", "small.png")))
    with Image.open(fusion / "04_slides/assets/mark.png") as im:
        im.resize((12, 12), Image.Resampling.LANCZOS).save(fusion / "04_slides/assets/small.png")
    result = audit(fusion, numbers=[1], package=build(fusion, (1,)))
    assert not result["errors"]
    data = result["pages"][0]["duties"][0]["elements"][0]["media"][0]
    assert data["source_sha256"] != data["native_sha256"] == data["svg_sha256"]
    Image.new("RGB", (12, 12), "black").save(fusion / "04_slides/assets/small.png")
    assert any("MEDIA" in e for e in audit(fusion, numbers=[1])["errors"])


def test_unmeasured_structure_and_style_need_comparison(fusion):
    op, sp = fusion / "02_outline.json", fusion / "03_spec.json"
    outline, spec = read(op), read(sp)
    duties = outline["visual_strategy"]["template_duties"]
    for i, role, reuse in [(0, "structure", "adapted"), (1, "style", "reference")]:
        duties[i].update(role=role, reuse=reuse, reason="去掉旧文字，保留主栏结构")
        del spec["slides"][i]["template_elements"]
        save(fusion, i + 1, f'<g data-duty-id="badge{i+1}" data-template-layout="{chr(65+i)}/{REF}">'
             '<text x="80" y="80">保留标题</text></g>')
    write(op, outline)
    write(sp, spec)
    result = audit(fusion, numbers=[1, 2])
    assert not result["errors"]
    assert [r["duties"][0]["status"] for r in result["pages"]] == ["review", "review"]
    assert [r["duties"][0]["reuse"] for r in result["pages"]] == ["adapted", "reference"]


def test_a_visible_sibling_cannot_rescue_a_hidden_badge(fusion):
    decoy = '<rect x="500" y="20" width="20" height="20" fill="#333333"/>'
    save(fusion, 1, marked("A", "badge1", picture("badge1", display="none") + decoy))
    report = audit(fusion, numbers=[1])["pages"][0]["duties"][0]
    assert report["status"] == "none" and report["reason"] == "HIDDEN"


@pytest.mark.parametrize("alpha,expected", [(0, "none"), (120, "review")])
def test_bitmap_alpha_is_not_an_opaque_logo(fusion, alpha, expected):
    library = fusion / "01_sources/templates/A"
    image = library / "assets/mark.png"
    Image.new("RGBA", (24, 24), (255, 255, 200, alpha)).save(image)
    op = fusion / "02_outline.json"
    outline = read(op)
    outline["visual_strategy"]["template_duties"][0]["source"] = _page(library, "02", REF)[0]
    write(op, outline)
    (fusion / "04_slides/assets/mark.png").write_bytes(image.read_bytes())
    row = audit(fusion, numbers=[1], package=build(fusion, (1,)))["pages"][0]["duties"][0]
    assert row["status"] == expected


def test_orphaned_media_is_not_a_picture_relationship(fusion):
    pack = build(fusion, (1,))
    broken = fusion / "06_output/broken.pptx"
    with ZipFile(pack) as source, ZipFile(broken, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "ppt/slides/slide1.xml":
                assert b'r:embed="' in data
                data = data.replace(b'r:embed="', b'r:embed="missing')
            target.writestr(name, data)
    assert any("slide 1 NATIVE_MEDIA" in msg for msg in audit(
        fusion, numbers=[1], package=broken)["errors"])


def test_manual_rebuild_has_one_address_and_needs_independent_comparison(fusion):
    sp, op = fusion / "03_spec.json", fusion / "02_outline.json"
    spec, outline = read(sp), read(op)
    outline["visual_strategy"]["template_duties"][0].update(reuse="adapted", reason="重画旧位图以删除烙字")
    spec["slides"][0]["template_elements"][0]["adapted_object"] = "redrawn"
    write(sp, spec)
    write(op, outline)
    assert not validate.validate_spec(sp, check_templates=True, allow_unapproved=True)
    rect = '<rect id="redrawn" x="8" y="8" width="12" height="12" fill="#ff0000"/>'
    save(fusion, 1, rect)
    result = audit(fusion, numbers=[1])
    assert not result["errors"]
    row, = result["pages"][0]["duties"]
    assert row["status"] == "review" and row["reason"] == "ADAPTED"
    save(fusion, 1, rect + rect)
    assert any("MARKER" in e for e in audit(fusion, numbers=[1])["errors"])


def test_native_extra_copy_is_reported_even_if_pixels_are_identical(fusion):
    original = marked("A", "badge1", picture("badge1"))
    save(fusion, 1, original + picture("extra"))
    pack = build(fusion, (1,))
    save(fusion, 1, original)
    assert any("UNDECLARED" in e for e in audit(fusion, numbers=[1], package=pack)["errors"])
