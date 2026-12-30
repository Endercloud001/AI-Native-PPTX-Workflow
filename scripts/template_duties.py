"""Candidate 1.3 Gate 1 changes and the single approved list of template duties."""
from difflib import SequenceMatcher
import hashlib
from itertools import combinations, zip_longest
from scripts.contract_checks import library_root


def duties(outline):
    return outline.get("visual_strategy", {}).get("template_duties", [])


def _targets(rows):
    return {d["duty_id"]: set(d["target_slides"]) for d in rows if d["required"]}


def measure_duties(rows, passed):
    """A duty is fulfilled only when every required page has passed."""
    targets = _targets(rows)
    wanted = {(key, n) for key, numbers in targets.items() for n in numbers}
    missing = wanted - set(passed)
    incomplete = {key for key, _ in missing}
    return dict(pairs=[len(wanted) - len(missing), len(wanted)] if wanted else None,
                duties=[len(targets) - len(incomplete), len(targets)] if targets else None,
                missing=[list(pair) for pair in sorted(missing)], ready=not missing)


def pilot_sizes(page_count):
    """Gate 2 must leave at least one page for the full build."""
    return range(2, min(4, page_count))


def _best_sample(pages, targets, risk):
    masks = dict.fromkeys(pages, 0)
    for bit, nums in enumerate(targets.values()):
        for n in nums:
            if n in masks:
                masks[n] |= 1 << bit
    # At most three representatives with the same coverage can ever be useful.
    buckets = {}
    for n in pages:
        bucket = buckets.setdefault(masks[n], [])
        bucket.append(n)
        bucket.sort(key=lambda i: (risk[i], -i), reverse=True)
        del bucket[3:]
    candidates = sorted(i for bucket in buckets.values() for i in bucket)
    best, score = None, (-1,)
    for size in pilot_sizes(len(pages)):
        for group in combinations(candidates, size):
            mask = 0
            for n in group:
                mask |= masks[n]
            rank = (mask.bit_count(), sum(risk[n][0] for n in group),
                    sum(risk[n][1] for n in group))
            if rank > score:
                best, score = group, rank
    if best is None:
        raise ValueError("A pilot needs two original pages and a remaining page")
    return best, score[0]


def select_pilot(outline, selected=None, *, deck=None):
    """Maximize distinct duties, then prefer high-density content, claims, fewer and earlier pages. Manual ties are valid."""
    pages = sorted(s["slide_number"] for s in outline["slides"])
    rows = duties(outline)
    targets = _targets(rows)
    policy = outline.get("visual_strategy", {}).get("pilot_policy", "strict")
    if policy not in ("strict", "representative"):
        raise ValueError(f"Unknown pilot policy: {policy!r}")
    risk = {s["slide_number"]: (1, len(s.get("required_claims", [])))
            if s.get("density") == "high" and s.get("page_type", "content") in
            {"content", "comparison", "data_chart", "timeline", "summary"} else (0, 0)
            for s in outline["slides"]}
    vertical = {n for duty in rows for feature in duty.get("required_features", [])
                if "竖排" in feature or "vertical_columns" in feature or "vertical-rl" in feature
                for n in duty["target_slides"]}
    if deck is not None and selected is None:
        from scripts.template_layout import vertical_slot
        for duty in rows:
            if duty.get("role") != "structure" or not duty.get("calibration"):
                continue
            try:
                _, calibration = _checked_source(deck, duty)
                if vertical_slot(calibration["layout"]):
                    vertical.update(duty["target_slides"])
            except (KeyError, OSError, SyntaxError, TypeError, ValueError):
                continue  # Source validation reports stale or missing calibration separately.
    for page in outline["slides"]:
        n = page["slide_number"]
        if page.get("page_type") == "toc" or n in vertical:
            risk[n] = (2, len(page.get("required_claims", [])))
        elif risk[n][0] and (page.get("page_type") in {"data_chart", "comparison", "timeline"}
                             or page.get("visual_intent") in {"chart", "diagram", "table", "icon_grid"}):
            risk[n] = (2, risk[n][1])
    manual = selected is not None
    if not manual:
        selected, _ = _best_sample(pages, targets, risk)
    elif (len(selected) not in pilot_sizes(len(pages)) or len(set(selected)) != len(selected)
          or any(type(n) is not int or n not in pages for n in selected)):
        raise ValueError("Use a proper subset of 2–3 distinct approved original pages for the pilot")
    hits = {k: sorted(nums.intersection(selected)) for k, nums in targets.items()}
    missing = sorted(k for k, hit in hits.items() if not hit)
    result = dict(pilot_slides=sorted(selected), covered={k: v for k, v in hits.items() if v},
                  missing=missing, next_step="prepare_pilot")
    if policy == "representative":
        if missing and manual:
            best, score = _best_sample(pages, targets, risk)
            if len(result["covered"]) < score:
                raise ValueError(f"Pilot coverage below maximum. Try pages {list(best)}.")
        sampled = {(key, n) for key, numbers in hits.items() for n in numbers}
        result.update(policy=policy, deferred=measure_duties(rows, sampled)["missing"])
    elif missing:
        result["next_step"] = "reselect_or_reapprove_gate1"
    return result


def require_pilot(outline, selected):
    """Reject invalid samples before dispatch and bind the same scope at Gate 2."""
    sample = select_pilot(outline, selected)
    if sample["next_step"] != "prepare_pilot":
        raise ValueError(f"Missing pilot duties {sample['missing']}. Reselect pages or revisit Gate 1.")
    if "deferred" in sample:
        return {k: sample[k] for k in ("policy", "covered", "missing", "deferred")}


def diff(old_outline, new_outline):
    """Compare the two displayed outlines, preserving removed text and duty identities."""
    result = {key: [] for key in ("added", "rewritten", "deleted", "moved_to_notes", "duties")}

    def record(field, before, after, **where):
        if before == after:
            return
        group = "added" if before is None else "deleted" if after is None else "rewritten"
        result[group].append(dict(field=field, before=before, after=after, **where))

    old_outline = old_outline or {}
    pages = [{p["slide_number"]: p for p in data.get("slides", [])} for data in (old_outline, new_outline)]
    for number in sorted(set(pages[0]) | set(pages[1])):
        previous, current = (p.get(number, {}) for p in pages)
        for key in ("action_title", "section", "page_type", "speaker_notes_hint", "source_refs", "required_claims"):
            record(key, previous.get(key), current.get(key), slide_number=number)
        for key in ("key_points", "must_show", "prediction_answers"):
            left, right = previous.get(key, []), current.get(key, [])
            for tag, start, end, new_start, new_end in SequenceMatcher(None, left, right).get_opcodes():
                if tag == "equal":
                    continue
                deleted = []
                for text in left[start:end]:
                    notes = current.get("speaker_notes_hint", "")
                    if text not in right and text in notes and text not in previous.get("speaker_notes_hint", ""):
                        result["moved_to_notes"].append(dict(slide_number=number, field=key,
                                                             before=text, after=notes))
                    else:
                        deleted.append(text)
                for before, after in zip_longest(deleted, right[new_start:new_end]):
                    record(key, before, after, slide_number=number)
    old, new = ({d["duty_id"]: d for d in duties(data)} for data in (old_outline, new_outline))
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            result["duties"].append(dict(duty_id=key, before=old.get(key), after=new.get(key)))
    for key in ("template_mode", "discarded_templates", "discarded_layouts", "require_native_master", "pilot_policy"):
        before, after = (data.get("visual_strategy", {}).get(key) for data in (old_outline, new_outline))
        if before != after:
            result["duties"].append(dict(field=key, before=before, after=after))
    for key in ("topic", "audience", "scenario", "language", "target_slide_count", "narrative_arc",
                "source_decisions"):
        record(key, old_outline.get(key), new_outline.get(key))
    return result


def verify_source(deck, duty):
    """Return a checked original page path, including a fresh digest of its local images."""
    return _checked_source(deck, duty)[0]


def _checked_source(deck, duty):
    from scripts.project_io import read
    from scripts.template_layout import _page, _template, verify_calibration

    root = library_root(deck)
    source = duty["source"]
    directory = _template(root, source["template_id"])
    data = None
    if "calibration" in duty:
        path = deck / duty["calibration"]
        if not path.resolve().is_relative_to((deck / "01_sources").absolute()):
            raise ValueError("Calibration outside this project's 01_sources")
        data = read(path)
        if not isinstance(data, dict) or data.get("source") != source:
            raise ValueError("Calibration identifies a different template, revision or page")
        verify_calibration(root, data)
    else:
        current, _ = _page(directory, source["layout_id"], source["template_layout_ref"])
        if current != source:
            raise ValueError("Original page or media changed; repeat preselection")
    if "reference_export" in duty:
        reference_package(deck, duty)
    return directory / source["template_layout_ref"], data


def reference_package(deck, duty):
    """A separate reviewed mapping binds the original package, page and exact SVG revision."""
    from pathlib import PurePosixPath
    from zipfile import BadZipFile
    from pptx import Presentation
    from pptx.exc import PythonPptxError
    from scripts.project_io import local, file_digest, read

    ref = duty["reference_export"]
    paths = {}
    for field, allowed in [("pptx", {"00_raw", "01_sources"}), ("mapping", {"01_sources"})]:
        value = ref[field]
        name = PurePosixPath(value)
        if (not name.parts or name.parts[0] not in allowed or name.as_posix() != value or ".." in name.parts
                or "\\" in value or ":" in value or name.suffix != (".pptx" if field == "pptx" else ".json")):
            raise ValueError(f"Invalid project reference {field}")
        path = paths[field] = local(deck / value)
        if file_digest(path) != ref[field + "_sha256"]:
            raise ValueError(f"Changed reference {field}")
    mapping = read(paths["mapping"])
    n = ref["original_page"]
    if (not isinstance(mapping, dict) or mapping.get("source") != duty["source"]
            or mapping.get("pptx_sha256") != ref["pptx_sha256"] or type(n) is not int
            or type(mapping.get("original_page")) is not int or mapping["original_page"] != n
            or not isinstance(mapping.get("basis"), str) or not mapping["basis"].strip()):
        raise ValueError("Missing verified mapping from this template revision to its original PPTX page")
    try:
        doc = Presentation(paths["pptx"])
        if not 1 <= n <= len(doc.slides) or doc.slide_width * 9 != doc.slide_height * 16:
            raise ValueError("Original page outside the mapped 16:9 presentation")
    except (BadZipFile, PythonPptxError) as exc:
        raise ValueError("Unreadable original presentation") from exc
    return paths["pptx"]


def approval_basis(deck, outline):
    """Recheck live sources on presentation, submission, replay and downstream readback."""
    errors = list(check_outline(deck, outline))
    if errors:
        raise ValueError(" | ".join(errors))
    basis = {}
    for duty in duties(outline):
        row = {"revision_sha256": duty["source"]["revision_sha256"]}
        if "calibration" in duty:
            row["calibration_sha256"] = hashlib.sha256((deck / duty["calibration"]).read_bytes()).hexdigest()
        if "reference_export" in duty:
            row["reference_export"] = duty["reference_export"]
        basis[duty["duty_id"]] = row
    return basis


def _visible(page):
    return [page["action_title"], *page["key_points"]]


def check_outline(deck, outline):
    """Run after JSON Schema validation. Duties are keyed in the outline only."""
    strategy = outline.get("visual_strategy", {})
    mode = strategy.get("template_mode")
    rows = duties(outline)
    discarded = strategy.get("discarded_templates", [])
    by_number = {page["slide_number"]: page for page in outline["slides"]}
    for number, page in by_number.items():
        for fact in page.get("must_show", []):
            if not any(fact in text for text in _visible(page)):
                yield f"slide {number}: must_show {fact!r} missing from approved title and key points"
        for answer in page.get("prediction_answers", []):
            if any(answer in text for text in _visible(page)):
                yield f"slide {number}: prediction answer {answer!r} exposed before reveal"
    if strategy.get("require_native_master"):
        yield "Native master inheritance cannot be guaranteed by the SVG converter; stop before Gate 1"
    if not mode:
        if rows or discarded:
            yield "Template promises and exclusions require an explicit template_mode"
        return
    if not rows and not discarded:
        yield f"{mode}: missing template mapping"
    if mode == "strict_template":
        if not any(d["required"] and d["role"] == "structure" for d in rows):
            yield "strict_template: missing required structural mapping"
        if discarded:
            yield "strict_template: cannot discard a specified template"
    used = {d["source"]["template_id"] for d in rows}
    excluded = set()
    for item in discarded:
        name = item["template_id"]
        if name in used or name in excluded:
            yield f"Template {name!r} is both used and discarded or discarded twice"
        excluded.add(name)
    seen, primary, page_roles = set(), {}, {}
    for duty in rows:
        key = duty["duty_id"]
        if key in seen:
            yield f"{key}: duplicate duty ID"
        seen.add(key)
        role, reuse, source = duty["role"], duty["reuse"], duty["source"]
        if (role == "style") != (reuse == "reference"):
            yield f"{key}: style reference cannot be claimed as structural or element reuse"
        if mode == "visual_reference" and role != "style":
            yield f"{key}: visual_reference only allows style duties"
        if reuse == "adapted" and not duty.get("reason"):
            yield f"{key}: state why the original must be adapted"
        if mode == "strict_template" and role == "structure":
            if not duty["required"] or reuse != "original" or not duty.get("calibration"):
                yield f"{key}: strict_template requires the original structure and a verifiable calibration"
        for number in duty["target_slides"]:
            if number not in by_number:
                yield f"{key}: no target slide {number}"
            elif role == "structure":
                page_type = by_number[number]["page_type"]
                if primary.setdefault(page_type, source["template_id"]) != source["template_id"]:
                    yield f"{key}: {page_type} has more than one primary template"
                if page_roles.setdefault(number, key) != key:
                    yield f"{key}: slide {number} already has primary duty {page_roles[number]}"
        try:
            verify_source(deck, duty)
        except (OSError, SyntaxError, TypeError, ValueError, KeyError) as exc:
            yield f"{key}: cannot verify original page. {exc}"


def check_spec(deck, outline, spec):
    if outline is None:
        if any(page.get("duty_refs") for page in spec["slides"]):
            yield "Duty references require the approved outline"
        return
    yield from check_outline(deck, outline)
    yield from _check_spec(deck, outline, spec)


def _check_spec(deck, outline, spec):
    """Check slide bindings after this outline has passed check_outline or Gate 1."""
    from scripts.claim_evidence import _leaves, _compact

    if "pilot_policy" in outline.get("visual_strategy", {}):
        try:
            require_pilot(outline, spec["pilot_slides"])
        except ValueError as exc:
            yield str(exc)
    approved = {s["slide_number"]: s for s in outline["slides"]}
    for page in spec["slides"]:
        number = page["slide_number"]
        if number not in approved:
            continue
        source_page = approved[number]
        if page["action_title"] != source_page["action_title"]:
            yield f"slide {number}: title differs from Gate 1"
        allowed = {d["duty_id"]: d for d in duties(outline) if number in d["target_slides"]}
        refs = set(page.get("duty_refs", []))
        decision = page.get("layout_decision", {})
        if "semantic_override" in decision:
            structures = [d for d in allowed.values() if d["role"] == "structure"]
            override = decision["semantic_override"]
            if (override.get("preserve_visual_genes") is not True or not override.get("reason", "").strip()
                    or source_page["page_type"] in {"cover", "toc", "section_divider", "ending"}
                    or not structures or any(d["duty_id"] not in refs or d["reuse"] != "adapted"
                    or not d.get("reason", "").strip() or page.get("template_layout_ref") !=
                    d["source"]["template_layout_ref"] or decision["layout_id"] != d["source"]["layout_id"]
                    for d in structures)):
                yield f"slide {number}: semantic_override requires approved adapted body structure"
        for key in sorted(refs - allowed.keys()):
            yield f"slide {number}: unknown or misplaced duty {key}"
        for key, duty in allowed.items():
            if key not in refs:
                if duty["required"]:
                    yield f"slide {number}: missing required duty {key}"
                continue
            if duty["role"] == "structure":
                ref = page.get("template_layout_ref")
                if ref and ref != duty["source"]["template_layout_ref"]:
                    yield f"slide {number}: wrong original page for duty {key}"
                decision = page.get("layout_decision", {})
                if (decision.get("mode") == "selected"
                        and decision.get("layout_id") != duty["source"]["layout_id"]):
                    yield f"slide {number}: layout selection differs from duty {key}"
        content = [text for block in page["blocks"] for text in _leaves(block["content"])]
        for field in ("must_show", "prediction_answers"):
            texts = content + ([_compact(page["action_title"])] if field == "must_show" else [])
            for phrase in source_page.get(field, []):
                if not any(_compact(phrase) in text for text in texts):
                    yield f"slide {number}: {field} {phrase!r} missing from planned block content"
