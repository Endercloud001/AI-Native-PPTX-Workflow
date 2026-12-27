"""Render a native deck for visual review. LibreOffice requires Poppler pdftoppm."""
from __future__ import annotations

import argparse
import filecmp
import gc
import hashlib
import json
import math
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import contract_versions as versions, render_evidence, validate

PROGIDS = {"powerpoint": "PowerPoint.Application", "wps": "Kwpp.Application"}
ENGINES = {"powerpoint": "powerpoint_com", "wps": "wps_com",
           "libreoffice": "libreoffice_fallback"}
FAILURE_MODE_SEVERITIES = {
    "FM-01": "P0",
    "FM-02": "P0",
    "FM-03": "P0",
    "FM-04": "P0",
    "FM-05": "P1",
    "FM-06": "P1",
    "FM-07": "P1",
    "FM-08": "P0",
}
VALID_SEVERITIES = {"P0", "P1"}
VALID_STATUSES = ("pending_visual_review", "needs_fix", "passed")


class RendererUnavailable(RuntimeError):
    """Only absent engines may be skipped in auto mode."""


def _owned_pid(app, engine, before):
    import pythoncom
    import win32com.client
    import win32process

    if engine == "powerpoint":
        try:
            hwnd = app.HWND
            if hwnd:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                return pid if pid not in before else None
        except (AttributeError, TypeError, pythoncom.com_error):
            pass

    # WPS 12.1 exposes an unusable HWND member in windowless mode.
    exe = "wpp.exe" if engine == "wps" else "POWERPNT.EXE"
    query = f"SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='{exe}'"
    candidates = []
    for p in win32com.client.GetObject("winmgmts:").ExecQuery(query):
        flags = set((p.CommandLine or "").lower().split())
        if int(p.ProcessId) in before or not flags.intersection({"-embedding", "/embedding"}):
            continue
        if engine == "wps" and "/automation" not in flags:
            continue
        candidates.append(int(p.ProcessId))
    return candidates[0] if len(candidates) == 1 else None


def _office_worker(pipe, engine, source, pages, width, height):
    """Keep all COM proxies inside a disposable STA process."""
    try:
        import pythoncom
        import win32com.client
        import win32process
    except ImportError as exc:
        pipe.send(("unavailable", str(exc)))
        return

    pythoncom.CoInitialize()
    app = deck = None
    owned = False
    try:
        before = set(win32process.EnumProcesses())
        try:
            app = win32com.client.DispatchEx(PROGIDS[engine])
        except pythoncom.com_error as exc:
            pipe.send(("unavailable", str(exc)))
            return
        try:
            pid = _owned_pid(app, engine, before)
            owned = bool(pid and app.Presentations.Count == 0)
            if owned:
                pipe.send(("owner", pid))
                pipe.recv()  # supervisor holds a stable process handle before Open
            # ReadOnly, Untitled, WithWindow (positional for late-bound WPS).
            deck = app.Presentations.Open(str(source), True, False, False)
            for n in range(1, deck.Slides.Count + 1):
                deck.Slides.Item(n).Export(str(pages / f"slide_{n:02d}.png"),
                                           "PNG", width, height)
        finally:
            try:
                if deck is not None:
                    deck.Close()
            finally:
                deck = None
                if owned:
                    if app.Presentations.Count == 0:
                        app.Quit()
                    else:
                        pipe.send(("shared", None))
    except Exception as exc:
        pipe.send(("error", str(exc)))
    finally:
        app = None
        gc.collect()
        pythoncom.CoUninitialize()
    pipe.send(("done", None))


def render_com(engine, source, pages, width, height, timeout):
    if sys.platform != "win32":
        raise RendererUnavailable(f"{engine} requires Windows")
    try:
        import win32api
        import win32con
        import win32event
    except ImportError as exc:
        raise RendererUnavailable(f"{engine} requires pywin32: {exc}") from exc

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_office_worker,
                          args=(child, engine, source, pages, width, height))
    deadline = time.monotonic() + timeout
    handle = None
    failure = None
    process.start()
    child.close()
    try:
        while parent.poll(max(0, deadline - time.monotonic())):
            try:
                kind, value = parent.recv()
            except EOFError:
                break
            if kind == "owner":
                handle = win32api.OpenProcess(win32con.SYNCHRONIZE | win32con.PROCESS_TERMINATE,
                                              False, value)
                parent.send(True)
            elif kind == "shared":
                handle.Close()
                handle = None
            elif kind == "error":
                failure = RuntimeError(f"{engine} export failed: {value}")
            elif kind == "unavailable":
                failure = RendererUnavailable(f"{PROGIDS[engine]} unavailable: {value}")
                break
            elif kind == "done":
                break
        process.join(max(0, deadline - time.monotonic()))
        if process.is_alive():
            raise TimeoutError(f"{engine} timed out after {timeout:g}s")
        if failure:
            raise failure
        if process.exitcode:
            raise RuntimeError(f"{engine} worker exited with {process.exitcode}")
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
            process.join(2)
        if handle is not None:
            try:
                if win32event.WaitForSingleObject(handle, 2000) == win32event.WAIT_TIMEOUT:
                    win32api.TerminateProcess(handle, 1)
                    win32event.WaitForSingleObject(handle, 2000)
            finally:
                handle.Close()


def render_libreoffice(source, pages, width, height, timeout):
    office = shutil.which("soffice")
    poppler = shutil.which("pdftoppm")
    if not office or not poppler:
        raise RendererUnavailable("LibreOffice requires soffice and Poppler pdftoppm on PATH")
    root = pages.parent
    deadline = time.monotonic() + timeout
    commands = [
        [office, f"-env:UserInstallation={(root / 'profile').as_uri()}", "--headless",
         "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(root), str(source)],
        [poppler, "-png", "-scale-to-x", str(width), "-scale-to-y", str(height),
         str(source.with_suffix(".pdf")), str(pages / "page")],
    ]
    for command in commands:
        subprocess.run(command, check=True, capture_output=True,
                       timeout=max(0, deadline - time.monotonic()))
    for path in pages.glob("page-*.png"):
        number = int(path.stem.split("-")[-1])
        path.rename(pages / f"slide_{number:02d}.png")


def _font(size):
    for name in ("msyhbd.ttc", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def make_contact_sheet(paths, output, name, renderer, numbers=None):
    """Tile pages in reading order with 16px gutters and a 64px banner."""
    count = len(paths)
    columns = min(4, math.ceil(math.sqrt(count)))
    rows = math.ceil(count / columns)
    width = columns * 496 + 16
    sheet = Image.new("RGB", (width, 64 + rows * 318 + 16), "#dce3ec")
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, width, 63), fill="#101e32")
    heading, label = _font(22), _font(16)
    meta = f"{count} slides  /  {renderer}"
    right = width - 16 - draw.textlength(meta, font=label)
    while name and draw.textlength(name, font=heading) > right - 40:
        name = name[:-1]
    draw.text((16, 32), name, font=heading, fill="white", anchor="lm")
    draw.text((right, 32), meta, font=label, fill="#93e8de", anchor="lm")
    for i, path in enumerate(paths):
        x, y = 16 + i % columns * 496, 80 + i // columns * 318
        with Image.open(path) as image:
            sheet.paste(image.convert("RGB").resize((480, 270), Image.Resampling.LANCZOS), (x, y))
        draw.rounded_rectangle((x, y+272, x+54, y+300), radius=5,
                               fill="#101e32", outline="white", width=2)
        draw.text((x+27, y+286), f"{numbers[i] if numbers else i+1:02d}", fill="white", font=label, anchor="mm")
    sheet.save(output)


def _collect_static_warnings(source, directory):
    """Non-blocking SVG static heuristics for a deck dir; [] for bare .pptx inputs."""
    slides = source / "04_slides"
    if not directory or not slides.is_dir() or not any(slides.glob("*.svg")):
        return []
    spec_path = source / "03_spec.json"
    return validate.collect_svg_static_warnings(
        slides, spec=spec_path if spec_path.is_file() else None)


def _report_pptx_path(deck, out, rendered_copy):
    """Keep custom exports self-contained when the original is outside the QA root."""
    allowed_root = out.parent if out.name == "05_qa" else out
    if deck.resolve().is_relative_to(allowed_root):
        return Path(os.path.relpath(deck, out)).as_posix()

    digest = hashlib.sha256()
    with rendered_copy.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    snapshot = out / f"qa_input_{digest.hexdigest()[:16]}.pptx"
    try:
        with snapshot.open("xb") as target, rendered_copy.open("rb") as source:
            shutil.copyfileobj(source, target)
    except FileExistsError:
        if (snapshot.is_symlink() or not snapshot.is_file()
                or not filecmp.cmp(snapshot, rendered_copy, shallow=False)):
            raise
    return snapshot.name


def render_qa(source, *, out_dir=None, renderer="auto", width=1920, height=1080, timeout=120):
    """Publish only after all pages have passed count, geometry and color checks."""
    source = Path(source).expanduser().resolve()
    directory = source.is_dir()
    deck = source / "06_output/deck.pptx" if directory else source
    project = source if directory else next(
        (p.parent for p in source.parents if p.name.lower() == "06_output"), None)
    registered = project and (project / "06_output/review/builds").is_dir()
    default_root = project if directory or registered else source.parent
    out = Path(out_dir).expanduser().resolve() if out_dir else default_root / "05_qa"
    if registered and (out != project / "05_qa" or out.resolve() != out):
        raise ValueError("Registered QA output outside project 05_qa")
    if project and out.name == "05_qa" and out.parent not in (project, source.parent):
        raise ValueError("Refusing QA output outside this project")
    for target in (out / "pages", out / "qa_report.json", out / "contact_sheet.png"):
        render_evidence.local(target)
    versions.require_current(project, report=out / "qa_report.json")
    # Standalone diagnostic exports have no authoring contract or spec.
    if project and versions.project_version(project, default=None) in versions.MULTI:
        from scripts.validate import validate_spec
        issues = validate_spec(project / "03_spec.json", allow_unapproved=True)
        if issues:
            raise ValueError(" | ".join(i.message for i in issues))
    if out.name == "05_qa" and out.parent != project:
        versions.require_current(out.parent)
    attempt = render_evidence.RenderAttempt(project, deck, out)
    try:
        if not deck.is_file() or deck.suffix.lower() != ".pptx":
            raise ValueError(f"Expected a .pptx file at {deck}")
        attempt.bind()
        report = _export(source, directory, deck, out, renderer, width, height, timeout, attempt)
        attempt.finish(report)
        return report
    except Exception as exc:
        attempt.fail(exc)
        raise


def _export(source, directory, deck, out, renderer, width, height, timeout, attempt):
    if width <= 0 or height <= 0 or width * 9 != height * 16:
        raise ValueError("Expected positive 16:9 dimensions")
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError("Expected positive finite timeout")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        # A stalled or shared Office server must never lock the user's original.
        copy = root / "input.pptx"
        shutil.copyfile(deck, copy)
        if render_evidence.file_digest(copy) != attempt.info["pptx_sha256"]:
            raise ValueError("Changed package during copy")
        count = len(Presentation(copy).slides)
        numbers = attempt.build["pages"] if attempt.build else list(range(1, count + 1))
        if count != len(numbers):
            raise ValueError("Build and package page counts differ")
        if attempt.build:
            warnings = []
            spec = render_evidence.read(attempt.deck / "03_spec.json")
            for n in numbers:
                svg = attempt.deck / "04_slides" / spec["slides"][n-1]["output_svg"]
                issues = validate.validate_svg(svg, spec=spec)
                if issues:
                    raise ValueError(f"slide {n}: {issues}")
                warnings.extend(validate.collect_svg_static_warnings(svg, spec=spec))
        else:
            warnings = _collect_static_warnings(source, directory)
        if not count:
            raise ValueError("Presentation has no slides")
        errors = []
        if renderer != "auto" and renderer not in ENGINES:
            raise ValueError(f"Unknown renderer: {renderer}")
        for engine in ENGINES if renderer == "auto" else [renderer]:
            attempt.engine(ENGINES[engine])
            pages = root / engine
            pages.mkdir()
            try:
                if engine == "libreoffice":
                    render_libreoffice(copy, pages, width, height, timeout)
                else:
                    render_com(engine, copy, pages, width, height, timeout)
                break
            except RendererUnavailable as exc:
                errors.append(str(exc))
        else:
            raise RendererUnavailable(" | ".join(errors))

        paths = [pages / f"slide_{i:02d}.png" for i in range(1, count + 1)]
        if set(pages.glob("*.png")) != set(paths):
            raise RuntimeError(f"{engine} did not export exactly {count} pages")
        records = []
        for n, path in enumerate(paths, 1):
            with Image.open(path) as image:
                if image.format != "PNG" or image.size != (width, height):
                    raise RuntimeError(f"{path.name}: unexpected format or size {image.size}")
                if not any(lo != hi for lo, hi in image.convert("RGB").getextrema()):
                    raise RuntimeError(f"{path.name}: blank slide")
            records.append(dict(slide_number=numbers[n-1], png_path=f"pages/{path.name}",
                                png_sha256=render_evidence.file_digest(path),
                                width=width, height=height, non_blank=True, issues=[]))
        if attempt.build:
            from scripts.contrast import render_targets
            for page in records:
                page["contrast_review"] = render_targets(attempt.build, page)
        sheet = root / "contact_sheet.png"
        make_contact_sheet(paths, sheet, source.name if directory else deck.stem, ENGINES[engine], numbers)
        report = dict(
            schema_version=versions.project_version(attempt.deck, report=out / "qa_report.json",
                                                    default=versions.CURRENT),
            pptx_path=_report_pptx_path(deck, out, copy), renderer=ENGINES[engine],
            fallback_warning=None if engine == "powerpoint" else
            f"Rendered by {ENGINES[engine]}. Recheck fonts and line breaks in PowerPoint.",
            rendered_at=datetime.now(timezone.utc).isoformat(), slide_count=count, pages=records,
            contact_sheet_path=sheet.name, p0_count=0, p1_count=0,
            status="pending_visual_review", checklist_ref="references/failure-modes-checklist.md",
            static_warnings=warnings, **attempt.info, render_id=attempt.id,
            contact_sheet_sha256=render_evidence.file_digest(sheet),
        )
        manifest = root / "qa_report.json"
        manifest.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        target = out / "pages"
        target.mkdir(exist_ok=True)
        for path in paths:
            path.replace(target / path.name)
        for old in target.glob("slide_*.png"):
            if old.stem[6:].isdigit() and pages / old.name not in paths:
                old.unlink()
        sheet.replace(out / sheet.name)
        manifest.replace(out / manifest.name)
        return report


def _resolve_report_path(source, out_dir=None):
    if out_dir is not None:
        report_path = Path(out_dir).expanduser().resolve() / "qa_report.json"
        if not report_path.is_file():
            raise FileNotFoundError(f"qa_report.json not found at {report_path}")
        return report_path
    path = Path(source).expanduser().resolve()
    if path.is_dir():
        for candidate in (path / "05_qa" / "qa_report.json", path / "qa_report.json"):
            if candidate.is_file():
                return candidate
        raise FileNotFoundError(f"qa_report.json not found under {path}")
    if path.is_file():
        if path.suffix.lower() == ".json":
            return path
        if path.suffix.lower() == ".pptx":
            base = next((parent.parent for parent in path.parents if parent.name.lower() == "06_output"
                         and (parent / "review/builds").is_dir()), path.parent)
            candidate = base / "05_qa" / "qa_report.json"
            if candidate.is_file():
                return candidate
            raise FileNotFoundError(f"qa_report.json not found at {candidate}")
        raise ValueError(f"Expected a deck directory, 05_qa directory, or qa_report.json: {path}")
    raise FileNotFoundError(f"QA report source not found: {path}")


def _parse_issue_spec(spec):
    parts = spec.split(":", 2)
    if len(parts) != 3:
        raise ValueError(f"Expected SLIDE:FM-XX[:SEVERITY]:DESCRIPTION, got {spec!r}")
    slide_raw, code_raw, rest = parts
    slide_token = slide_raw.strip()
    if not re.fullmatch(r"-?\d+", slide_token):
        raise ValueError(f"Invalid slide number in issue spec: {spec!r}")
    slide_number = int(slide_token)
    code = code_raw.strip()
    severity = None
    description = rest
    if ":" in rest:
        maybe_sev, after_sev = rest.split(":", 1)
        sev_token = maybe_sev.strip()
        if sev_token in VALID_SEVERITIES or re.fullmatch(r"P\d+", sev_token, re.IGNORECASE):
            severity = sev_token
            description = after_sev
    record = {"slide_number": slide_number, "code": code, "description": description}
    if severity is not None:
        record["severity"] = severity
    return record


def _normalize_issue(item, pages_by_slide):
    if isinstance(item, str):
        item = _parse_issue_spec(item)
    if not isinstance(item, dict):
        raise ValueError(f"Expected issue dict or spec string, got {type(item).__name__}")
    extra = set(item.keys()) - {"slide_number", "code", "description", "severity"}
    if extra:
        raise ValueError(f"Unexpected issue fields: {sorted(extra)}")
    slide_number = item.get("slide_number")
    if isinstance(slide_number, bool) or not isinstance(slide_number, int):
        raise ValueError(f"Invalid slide_number: {slide_number!r}")
    if slide_number not in pages_by_slide:
        raise ValueError(f"slide_number {slide_number} out of range for pages {sorted(pages_by_slide)}")
    code = item.get("code")
    if not isinstance(code, str) or code not in FAILURE_MODE_SEVERITIES:
        raise ValueError(f"Invalid failure mode code: {code!r}")
    severity = item.get("severity")
    if severity is None:
        severity = FAILURE_MODE_SEVERITIES[code]
    elif not isinstance(severity, str) or severity not in VALID_SEVERITIES:
        raise ValueError(f"Invalid severity: {severity!r}")
    if FAILURE_MODE_SEVERITIES[code] == "P0" and severity != "P0":
        raise ValueError(f"{code} requires P0")
    description = item.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("Issue description must be a non-empty string")
    return slide_number, {"code": code, "severity": severity, "description": description.strip()}


def _load_issues_json(raw):
    text = raw.strip()
    if text.startswith(("[", "{")):
        data = json.loads(text)
    else:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise ValueError(f"--issues-json is neither valid JSON nor an existing file: {raw}")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("--issues-json must be a JSON array of issue records")
    return data


def _atomic_write_json(path, payload):
    content = json.dumps(payload, indent=2, ensure_ascii=False)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
        tmp_path.replace(path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def record_visual_review(source, **kwargs):
    from scripts.project_lock import exclusive
    path = _resolve_report_path(source, out_dir=kwargs.get("out_dir"))
    project = path.parent.parent if path.parent.name == "05_qa" else path.parent
    if versions.project_version(project, report=path) != versions.CANDIDATE:
        return _record_review(source, **kwargs)
    versions.require_current(project, report=path)
    with exclusive(project / "06_output/review/score.lock"):
        report = render_evidence.read(path)
        receipt = project / "06_output/review/reviews" / f"{report.get('render_id')}.json"
        if report.get("status") == "passed" or (receipt.exists() and render_evidence.read(receipt).get("sealed")):
            raise ValueError("Sealed report is immutable. Rebuild and render a revision.")
        return _record_review(source, **kwargs)


def _record_review(
    source,
    *,
    issues=None,
    clear_slides=None,
    summary=None,
    status=None,
    out_dir=None,
    render_id=None,
    review_file=None,
):
    """Validate and atomically update visual review findings in qa_report.json."""
    report_path = _resolve_report_path(source, out_dir=out_dir)
    project = report_path.parent.parent if report_path.parent.name == "05_qa" else report_path.parent
    versions.require_current(project, report=report_path)
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict):
        raise ValueError("qa_report.json root must be a JSON object")
    if report.get("purpose") in {"pilot", "final"}:
        if Path(source).suffix.lower() == ".pptx" and (
            report_path.parent / report["pptx_path"]
        ).resolve() != Path(source).resolve():
            raise ValueError("Cannot record review for a different PPTX")
        render_evidence.check_render(project, report)
    if review_file is not None or render_id is not None:
        from scripts.review_packet import validate_review
        if not review_file or not render_id or render_id != report.get("render_id"):
            raise ValueError("Pass the current --render-id and --review-file together")
        if issues or clear_slides:
            raise ValueError("Submit page issues in the bound review")
        path = Path(review_file).absolute()
        if not path.resolve().is_relative_to(project.resolve()):
            raise ValueError("Review file outside project")
        review = render_evidence.read(path)
        lines = validate_review(project, report, review)
        if status == "passed" and report.get("purpose") != "final":
            raise ValueError("Pilot review cannot grant final sign-off")
        from scripts.issue_history import record_dispositions
        if status is not None and status not in VALID_STATUSES:
            raise ValueError("Unknown review status")
        from scripts.approvals import atomic, digest, local
        rejection = local(project / "06_output/review/rejected" / (report["build_id"] + ".json"))
        if rejection.exists() and not lines:
            raise ValueError("Red lines require a rebuild and a fresh independent review")
        if lines:
            atomic(rejection, {"render_id": render_id, "open_red_lines": lines})
        active = record_dispositions(project, report, review)
        for page in report["pages"]:
            page["issues"] = active[page["slide_number"]]
        for level in ("P0", "P1"):
            report[level.lower() + "_count"] = sum(issue["severity"] == level
                for items in active.values() for issue in items)
        report.update(review=review, reviewed_at=review["rechecked_at"], open_red_lines=lines,
                      status="needs_fix" if lines or report["p0_count"] else status or "pending_visual_review")
        from scripts.signoff import decide
        report.pop("page_reviews", None)
        report.pop("approval_basis", None)
        decide(project, report, status)
        receipt = {"sha256": digest(report), "render_id": render_id}
        if report["schema_version"] == versions.CANDIDATE:
            render_evidence.check_render(project, report)
            validate_review(project, report, review)
            receipt.update(sealed=report["status"] == "passed", build_id=report["build_id"],
                           packet_id=review["packet_id"], pptx_sha256=report["pptx_sha256"])
        _atomic_write_json(report_path, report)
        atomic(project / "06_output/review/reviews" / (render_id + ".json"), receipt)
        return report
    if report.get("purpose") in {"pilot", "final"}:
        raise ValueError("Registered reviews require --render-id and --review-file. P0 cannot be downgraded.")
    slide_count = report.get("slide_count")
    pages = report.get("pages")
    if isinstance(slide_count, bool) or not isinstance(slide_count, int) or slide_count < 1:
        raise ValueError(f"Invalid slide_count in {report_path}: {slide_count!r}")
    if not isinstance(pages, list) or len(pages) != slide_count:
        raise ValueError(f"Expected {slide_count} pages in {report_path}")
    pages_by_slide = {}
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError(f"Invalid page record in {report_path}")
        num = page.get("slide_number")
        if isinstance(num, bool) or not isinstance(num, int) or num < 1:
            raise ValueError(f"Invalid page slide_number in {report_path}: {num!r}")
        if num in pages_by_slide or not isinstance(page.get("issues"), list):
            raise ValueError(f"Duplicate slide_number or invalid issues list for slide {num}")
        pages_by_slide[num] = page

    slides_to_clear = []
    if clear_slides is not None:
        if isinstance(clear_slides, (str, bytes, int, dict)):
            raise ValueError("clear_slides must be a sequence of slide numbers")
        for num in clear_slides:
            if isinstance(num, bool) or not isinstance(num, int) or num not in pages_by_slide:
                raise ValueError(f"clear_slides value {num!r} out of range for pages {sorted(pages_by_slide)}")
            slides_to_clear.append(num)

    normalized_issues = []
    if issues is not None:
        if isinstance(issues, (str, bytes, dict)):
            raise ValueError("issues must be a sequence of issue records or specs")
        for item in issues:
            normalized_issues.append(_normalize_issue(item, pages_by_slide))

    if summary is not None and not isinstance(summary, str):
        raise ValueError("summary must be a string")
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status!r}")

    for num in slides_to_clear:
        pages_by_slide[num]["issues"] = []

    seen_by_slide = {}
    for num, page in pages_by_slide.items():
        deduped = []
        seen = set()
        for entry in page["issues"]:
            if not isinstance(entry, dict) or entry.get("severity") not in VALID_SEVERITIES:
                raise ValueError(f"Invalid issue entry on slide {page['slide_number']}: {entry!r}")
            key = (entry.get("code"), entry.get("severity"), entry.get("description"))
            if key not in seen:
                seen.add(key)
                deduped.append(entry)
        page["issues"] = deduped
        seen_by_slide[num] = seen

    for num, record in normalized_issues:
        key = (record["code"], record["severity"], record["description"])
        if key not in seen_by_slide[num]:
            seen_by_slide[num].add(key)
            pages_by_slide[num]["issues"].append(record)

    p0_count = 0
    p1_count = 0
    for page in pages:
        for entry in page["issues"]:
            if entry["severity"] == "P0":
                p0_count += 1
            else:
                p1_count += 1

    has_blank = any(page.get("non_blank") is False for page in pages)
    if status is None:
        resolved_status = "needs_fix" if (p0_count > 0 or has_blank) else "pending_visual_review"
    else:
        if status == "passed" and (p0_count > 0 or has_blank):
            raise ValueError("Cannot set status to 'passed' when P0 issues or blank slides remain")
        if status == "passed":
            raise ValueError("passed requires current approval evidence and page reviews")
        resolved_status = status

    report["p0_count"] = p0_count
    report["p1_count"] = p1_count
    report["status"] = resolved_status
    report["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    if summary is not None:
        report["visual_review_summary"] = summary

    _atomic_write_json(report_path, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--renderer", choices=["auto", *ENGINES], default="auto")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--record-review", action="store_true")
    parser.add_argument("--render-id")
    parser.add_argument("--review-file", type=Path)
    parser.add_argument("--issue", action="append", default=[],
                        metavar="SLIDE:FM-XX[:SEVERITY]:DESCRIPTION")
    parser.add_argument("--issues-json", default=None, metavar="JSON_OR_FILE")
    parser.add_argument("--clear-slide", action="append", type=int, default=[], metavar="N")
    parser.add_argument("--summary", default=None)
    parser.add_argument("--status", choices=list(VALID_STATUSES), default=None)
    parser.add_argument("--json", action="store_true")
    args = vars(parser.parse_args(argv))
    as_json = args.pop("json")
    record_review = args.pop("record_review")
    render_id = args.pop("render_id")
    review_file = args.pop("review_file")
    cli_issues = args.pop("issue")
    issues_json = args.pop("issues_json")
    clear_slides = args.pop("clear_slide")
    summary = args.pop("summary")
    status = args.pop("status")
    try:
        if record_review:
            combined_issues = list(cli_issues)
            if issues_json is not None:
                combined_issues.extend(_load_issues_json(issues_json))
            report = record_visual_review(
                args["source"],
                issues=combined_issues, render_id=render_id, review_file=review_file,
                clear_slides=clear_slides,
                summary=summary,
                status=status,
                out_dir=args["out_dir"],
            )
        else:
            if any((render_id, review_file, cli_issues, issues_json is not None, clear_slides,
                    summary is not None, status is not None)):
                raise ValueError("Review options require --record-review")
            report = render_qa(**args)
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "errors": [str(exc)]}))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(report))
    elif record_review:
        print(f"{report['status']} | P0={report['p0_count']} P1={report['p1_count']} | "
              f"{report['slide_count']} slides")
    else:
        print(f"{report['renderer']} | {report['slide_count']} slides | {report['contact_sheet_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
