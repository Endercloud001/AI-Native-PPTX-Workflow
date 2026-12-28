"""T21. Compare independent readings of one held-out talk with live_talk review signals."""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from zipfile import BadZipFile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.exc import PythonPptxError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.project_io import atomic, local, timestamp
from scripts.contract_versions import schema_dir
from scripts.density import native_density


_HOSTS = {"wps": "wps_com", "powerpoint": "powerpoint_com", "libreoffice": "libreoffice_fallback"}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate field: {key}")
        result[key] = value
    return result


def _fields(data, expected, label):
    if not isinstance(data, dict):
        raise ValueError(f"{label}: expected an object")
    if difference := set(data) ^ expected:
        raise ValueError(f"{label}: missing or unexpected fields {sorted(difference)}")


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected nonempty text")
    return value


def _validate(study):
    expected = {"study_id", "source", "held_out", "independent", "reviewer", "renderer",
                "package", "package_sha256", "pages"}
    if isinstance(study, dict) and "qa_report" in study:
        expected.update(("qa_report", "qa_report_sha256"))
        _text(study["qa_report"], "qa_report")
    _fields(study, expected, "study")
    for name in ("study_id", "source", "renderer", "package", "package_sha256"):
        _text(study[name], name)
    for name in ("held_out", "independent"):
        if study[name] is not True:
            raise ValueError(f"{name}: explicit true required")
    if study["renderer"] not in (*_HOSTS, *_HOSTS.values()):
        raise ValueError("renderer: expected PowerPoint, WPS or LibreOffice")
    reviewer = study["reviewer"]
    if not isinstance(reviewer, dict) or reviewer.get("kind") not in ("agent", "human"):
        raise ValueError("reviewer.kind: expected agent or human")
    human = reviewer["kind"] == "human"
    _fields(reviewer, {"id", "kind", "attestation"} if human else {"id", "kind"}, "reviewer")
    _text(reviewer["id"], "reviewer.id")
    if human:
        _text(reviewer["attestation"], "reviewer.attestation")

    if not isinstance(study["pages"], list):
        raise ValueError("pages: expected a list of readings in original order")
    for n, page in enumerate(study["pages"], 1):
        _fields(page, {"slide_number", "image", "image_sha256", "judgment", "feedback"}, f"page {n}")
        if type(page["slide_number"]) is not int or page["slide_number"] != n:
            raise ValueError(f"slide_number: expected original page {n}")
        if page["judgment"] not in ("crowded", "readable_table", "readable"):
            raise ValueError(f"page {n}: invalid judgment")
        for key in ("feedback", "image", "image_sha256"):
            _text(page[key], f"page {n}: {key}")
    required = {"crowded", "readable_table"}
    if missing := required - {page["judgment"] for page in study["pages"]}:
        raise ValueError(f"pages: missing judgments {sorted(missing)}")


def _bound(root, record, key):
    name = Path(record[key])
    if name.anchor or ".." in name.parts:
        raise ValueError(f"{name}: expected a path relative to the study directory")
    data = local(root / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != record[key + "_sha256"]:
        raise ValueError(f"{name}: {key}_sha256 mismatch")
    return data


def _projection(root, page):
    name = Path(page["image"])
    expected = f"slide_{page['slide_number']:02d}.png"
    if name.name != expected:
        raise ValueError(f"Expected original image {expected}, got {name}")
    data = _bound(root, page, "image")
    try:
        with Image.open(BytesIO(data)) as png:
            if png.format != "PNG":
                raise ValueError(f"{name}: not a PNG")
            png.verify()
        with Image.open(BytesIO(data)) as png:
            if not any(lo != hi for lo, hi in png.convert("RGB").getextrema()):
                raise ValueError(f"{name}: blank slide")
            if png.width * 9 != png.height * 16:
                raise ValueError(f"{name}: expected a 16:9 projection size")
            return list(png.size)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"{name}: invalid PNG") from exc


def _match(record, label, **expected):
    for key, value in expected.items():
        if (not isinstance(record, dict) or type(record.get(key)) is not type(value)
                or record[key] != value):
            raise ValueError(f"{label}: {key} does not match the study")


def _check_package_path(root, study, qa):
    # Mirror render_qa's export convention. A custom output directory contains
    # a digest-named copy when the original is outside its allowed QA root.
    directory = (root / study["qa_report"]).parent
    allowed = directory.parent if directory.name == "05_qa" else directory
    package = root / study["package"]
    if package.is_relative_to(allowed):
        expected = Path(os.path.relpath(package, directory)).as_posix()
        _match(qa, "qa_report", pptx_path=expected)
        return
    snapshot = f"qa_input_{study['package_sha256'][:16]}.pptx"
    _match(qa, "qa_report", pptx_path=snapshot)
    path = local(directory / snapshot)
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != study["package_sha256"]:
        raise ValueError("qa_report: pptx_path snapshot missing or changed")


def _host_evidence(root, study, pages):
    if "qa_report" not in study:
        return dict(host_evidence="declared_only")
    qa = json.loads(_bound(root, study, "qa_report").decode("utf-8-sig"), object_pairs_hook=_unique)
    # A density study may use a pending diagnostic export. Check the versioned
    # contract on the hashed bytes without invoking deck sign-off or migration.
    from jsonschema import Draft202012Validator

    version = qa.get("schema_version") if isinstance(qa, dict) else None
    schema = json.loads((schema_dir(version) / "qa_report.schema.json").read_text(encoding="utf-8"))
    if error := next(Draft202012Validator(schema).iter_errors(qa), None):
        raise ValueError(f"qa_report {error.json_path}: {error.message}")
    _match(qa, "qa_report", pptx_sha256=study["package_sha256"],
           renderer=study["renderer"], slide_count=len(pages))
    if qa.get("purpose") not in ("diagnostic", "final"):
        raise ValueError("qa_report: expected a diagnostic or final purpose")
    _check_package_path(root, study, qa)
    try:
        timestamp(qa["rendered_at"])
    except ValueError as exc:
        raise ValueError("qa_report: invalid rendered_at") from exc
    rid = _text(qa.get("render_id"), "qa_report.render_id")
    if not isinstance(qa.get("pages"), list) or len(qa["pages"]) != len(pages):
        raise ValueError("qa_report: incomplete pages")
    directory = Path(study["qa_report"]).parent
    for page, record in zip(pages, qa["pages"], strict=True):
        n = page["slide_number"]
        width, height = page["display_px"]
        _match(record, f"qa_report page {n}", slide_number=n, png_sha256=page["image_sha256"],
               width=width, height=height, non_blank=True)
        name = _text(record.get("png_path"), f"qa_report page {n}: png_path")
        if directory / name != Path(page["image"]):
            raise ValueError(f"qa_report page {n}: png_path does not match the study")
    return dict(host_evidence="matched_qa_report", render_id=rid)


def _outcome(crowded, flagged):
    if crowded:
        return "hit" if flagged else "missed"
    return "false_positive" if flagged else "true_negative"


def _summary(pages, rule):
    result = {}
    for outcome in ("hit", "false_positive", "missed", "true_negative"):
        slides = [p["slide_number"] for p in pages if p[rule] == outcome]
        result[outcome] = dict(count=len(slides), slides=slides)
    return result


def evaluate(path: Path) -> dict:
    raw = path.read_bytes()
    study = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    _validate(study)
    study["renderer"] = _HOSTS.get(study["renderer"], study["renderer"])
    root = path.resolve().parent
    if Path(study["package"]).suffix.lower() != ".pptx":
        raise ValueError("package: expected a .pptx file")
    slides = Presentation(BytesIO(_bound(root, study, "package"))).slides
    if len(study["pages"]) != len(slides):
        raise ValueError(f"pages: expected all {len(slides)} original slides")
    pages = []
    for page, slide in zip(study["pages"], slides, strict=True):
        display = _projection(root, page)
        if pages and display != pages[0]["display_px"]:
            raise ValueError(f"{page['image']}: inconsistent display size")
        native = native_density(slide.element, "live_talk")
        crowded = page["judgment"] == "crowded"
        pages.append(dict(page, display_px=display, native=native,
                          any_signal=_outcome(crowded, bool(native["signals"])),
                          combined=_outcome(crowded, native["combined"])))
    return dict(study, kind="density_holdout", scenario="live_talk",
                judgments_sha256=hashlib.sha256(raw).hexdigest(),
                **_host_evidence(root, study, pages),
                human_attested=study["reviewer"]["kind"] == "human",
                advisory_only=True, release_authority=False, pages=pages,
                summary={rule: _summary(pages, rule) for rule in ("any_signal", "combined")})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("judgments", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = evaluate(args.judgments)
        if args.output:
            if args.output.exists():
                if args.output.suffix.lower() != ".json":
                    raise ValueError("output would overwrite evidence")
                old = json.loads(local(args.output).read_text(encoding="utf-8-sig"))
                if (not isinstance(old, dict) or old.get("kind") != "density_holdout"
                        or old.get("study_id") != report["study_id"]):
                    raise ValueError("output would overwrite another record")
            atomic(args.output, report)
    except (OSError, ValueError, KeyError, BadZipFile, PythonPptxError, etree.XMLSyntaxError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    print(json.dumps(report, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
