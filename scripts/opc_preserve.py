"""Lossless partial PPTX revision and full transitive OPC dependency closure verification."""
from __future__ import annotations

import hashlib
from pathlib import Path
import posixpath
import re
from typing import Any, Mapping, Sequence
import zipfile

from lxml import etree as ET

from scripts.project_io import file_digest

REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

RT_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
RT_SLIDE_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
RT_NOTES_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
RT_SLIDE_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"

_NUM_SUFFIX_RE = re.compile(r"^(.*?)(\d+)(\.[^./]+)$")


class OpcPreserveError(RuntimeError):
    """Raised when a preserved slide or any of its transitive OPC dependencies is damaged or missing."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rels_path_for(part_path: str) -> str:
    if not part_path:
        return "_rels/.rels"
    directory, filename = posixpath.split(part_path)
    return posixpath.join(directory, "_rels", f"{filename}.rels") if directory else f"_rels/{filename}.rels"


def _resolve_target(source_part: str, target: str) -> str:
    base_dir = posixpath.dirname(source_part)
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _parse_rels(zf: zipfile.ZipFile, part_path: str) -> list[dict[str, str]]:
    rels_part = _rels_path_for(part_path)
    if rels_part not in zf.namelist():
        return []
    root = ET.fromstring(zf.read(rels_part))
    rows: list[dict[str, str]] = []
    for rel in root.findall(f"{{{REL_NS}}}Relationship"):
        rows.append(
            {
                "id": rel.get("Id", ""),
                "type": rel.get("Type", ""),
                "target": rel.get("Target", ""),
                "target_mode": rel.get("TargetMode", ""),
            }
        )
    return rows


def _ordered_slide_parts(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    """Return ordered list of (rId, normalized_part_path) from ppt/presentation.xml."""
    pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
    rels = {r["id"]: _resolve_target("ppt/presentation.xml", r["target"]) for r in _parse_rels(zf, "ppt/presentation.xml")}
    ordered: list[tuple[str, str]] = []
    sld_lst = pres_root.find(f"{{{PML_NS}}}sldIdLst")
    if sld_lst is not None:
        for sld_id in sld_lst.findall(f"{{{PML_NS}}}sldId"):
            rid = sld_id.get(f"{{{R_NS}}}id", "")
            if rid in rels:
                ordered.append((rid, rels[rid]))
    return ordered


def collect_slide_closure(zf: zipfile.ZipFile, slide_part: str) -> set[str]:
    """Recursively collect every OPC part and .rels file reachable from ``slide_part``.

    Follows slide -> slideLayout -> slideMaster -> theme, media (images/audio/video),
    charts (+ chart rels + embeddings), diagrams, notesSlides (+ notesMaster), etc.
    Does not traverse back into sibling slides from a shared slideLayout/slideMaster.
    """
    names = set(zf.namelist())
    if slide_part not in names:
        raise OpcPreserveError(f"Slide part missing in package: {slide_part}")
    visited: set[str] = set()
    queue: list[str] = [slide_part]

    while queue:
        part = queue.pop(0)
        if part in visited:
            continue
        if part not in names:
            raise OpcPreserveError(f"Dangling OPC dependency target missing: {part}")
        visited.add(part)
        rels_part = _rels_path_for(part)
        if rels_part in names:
            visited.add(rels_part)
            for rel in _parse_rels(zf, part):
                if rel["target_mode"].lower() == "external":
                    continue
                target = _resolve_target(part, rel["target"])
                # Avoid hopping from notesSlide/slideLayout back to unrelated slides
                if rel["type"] == RT_SLIDE and target != slide_part:
                    continue
                if target not in names:
                    raise OpcPreserveError(f"Dangling relationship in {rels_part}: {rel['target']} -> {target}")
                if target not in visited:
                    queue.append(target)
    return visited


def _content_type_check(zf: zipfile.ZipFile, parts: set[str]) -> None:
    if "[Content_Types].xml" not in zf.namelist():
        raise OpcPreserveError("Package missing [Content_Types].xml")
    root = ET.fromstring(zf.read("[Content_Types].xml"))
    defaults = {el.get("Extension", "").lower() for el in root.findall(f"{{{CT_NS}}}Default")}
    overrides = {el.get("PartName", "").lstrip("/") for el in root.findall(f"{{{CT_NS}}}Override")}
    for part in sorted(parts):
        if part in overrides:
            continue
        ext = posixpath.splitext(part)[1].lstrip(".").lower()
        if ext not in defaults:
            raise OpcPreserveError(f"Part {part} has no Content_Types Override or Default for .{ext}")


def verify_preserved_closure(
    source_pptx: str | Path,
    output_pptx: str | Path,
    preserved_map: Mapping[int, int],
) -> dict[str, Any]:
    """Verify every preserved slide's full transitive OPC closure matches ``source_pptx`` byte-for-byte.

    ``preserved_map`` maps 1-based output slide position -> 1-based original slide index in ``source_pptx``.
    """
    src_path = Path(source_pptx).resolve()
    out_path = Path(output_pptx).resolve()
    verified_parts: set[str] = set()

    with zipfile.ZipFile(src_path, "r") as zsrc, zipfile.ZipFile(out_path, "r") as zout:
        src_slides = _ordered_slide_parts(zsrc)
        out_slides = _ordered_slide_parts(zout)
        out_names = set(zout.namelist())

        for out_pos, orig_idx in sorted(preserved_map.items()):
            if orig_idx < 1 or orig_idx > len(src_slides):
                raise OpcPreserveError(f"original_slide_index {orig_idx} out of range (source has {len(src_slides)} slides)")
            if out_pos < 1 or out_pos > len(out_slides):
                raise OpcPreserveError(f"Output position {out_pos} out of range (output has {len(out_slides)} slides)")

            _, src_slide_part = src_slides[orig_idx - 1]
            _, out_slide_part = out_slides[out_pos - 1]
            if out_slide_part != src_slide_part:
                raise OpcPreserveError(
                    f"Preserved slide {out_pos} moved from {src_slide_part} to {out_slide_part}"
                )

            src_closure = collect_slide_closure(zsrc, src_slide_part)
            out_closure = collect_slide_closure(zout, out_slide_part)

            missing = src_closure - out_names
            if missing:
                raise OpcPreserveError(f"Preserved slide {orig_idx} missing OPC part(s): {sorted(missing)}")
            if src_closure != out_closure:
                raise OpcPreserveError(
                    f"Preserved slide {orig_idx} closure drifted: "
                    f"missing={sorted(src_closure - out_closure)}, extra={sorted(out_closure - src_closure)}"
                )

            for part in sorted(src_closure):
                src_hash = _sha256(zsrc.read(part))
                out_hash = _sha256(zout.read(part))
                if src_hash != out_hash:
                    raise OpcPreserveError(
                        f"Preserved part SHA-256 mismatch for {part} (source={src_hash[:12]}, output={out_hash[:12]})"
                    )
                verified_parts.add(part)

        _content_type_check(zout, verified_parts)

    return {
        "static_integrity_verified": True,
        "preserved_slide_count": len(preserved_map),
        "verified_part_count": len(verified_parts),
        "verified_parts": sorted(verified_parts),
        "unverified_runtime_aspects": [
            "slideshow_animation_playback",
            "embedded_video_audio_playback",
        ],
    }


def _allocate_part_name(part_path: str, occupied: set[str]) -> str:
    """Allocate a clean, standard numeric OPC part name that does not collide with ``occupied``."""
    m = _NUM_SUFFIX_RE.match(part_path)
    if m:
        prefix, num_str, ext = m.groups()
        n = int(num_str)
        while True:
            cand = f"{prefix}{n}{ext}"
            if cand not in occupied:
                occupied.add(cand)
                return cand
            n += 1
    stem, ext = posixpath.splitext(part_path)
    n = 1
    while True:
        cand = f"{stem}_{n}{ext}"
        if cand not in occupied:
            occupied.add(cand)
            return cand
        n += 1


def _next_rid(existing_rids: set[str]) -> str:
    n = max((int(m.group(1)) for r in existing_rids if (m := re.fullmatch(r"rId(\d+)", r))), default=0) + 1
    while f"rId{n}" in existing_rids:
        n += 1
    rid = f"rId{n}"
    existing_rids.add(rid)
    return rid


def _rel_target_relative(from_part: str, to_part: str) -> str:
    return posixpath.relpath(to_part, posixpath.dirname(from_part))


def _rewrite_rels_xml(raw_rels: bytes, old_owner: str, new_owner: str, part_map: Mapping[str, str]) -> bytes:
    root = ET.fromstring(raw_rels)
    for rel in root.findall(f"{{{REL_NS}}}Relationship"):
        if rel.get("TargetMode", "").lower() == "external":
            continue
        old_target = _resolve_target(old_owner, rel.get("Target", ""))
        new_target = part_map.get(old_target, old_target)
        rel.set("Target", _rel_target_relative(new_owner, new_target))
    return ET.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def merge_preserved_deck(
    *,
    source_pptx: str | Path,
    rebuilt_pptx: str | Path | None,
    plans: Sequence[Any],
    output_pptx: str | Path,
    expected_source_sha256: str | None = None,
) -> dict[str, Any]:
    """Merge rebuilt slides into ``source_pptx`` while keeping preserved slides & their full OPC closures untouched."""
    src_path = Path(source_pptx).resolve()
    if not src_path.is_file():
        raise OpcPreserveError(f"source_pptx not found: {src_path}")
    actual_sha = file_digest(src_path)
    if expected_source_sha256 and actual_sha.lower() != expected_source_sha256.lower():
        raise OpcPreserveError(
            f"source_pptx SHA-256 mismatch: expected {expected_source_sha256}, got {actual_sha}"
        )

    out_path = Path(output_pptx).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(src_path, "r") as zsrc:
        src_slides = _ordered_slide_parts(zsrc)
        parts: dict[str, bytes] = {info.filename: zsrc.read(info.filename) for info in zsrc.infolist()}
        occupied = set(parts.keys())

        # Determine protected closure of all preserved slides
        preserved_indices: set[int] = set()
        preserved_map: dict[int, int] = {}
        protected_parts: set[str] = set()
        for out_pos, plan in enumerate(plans, 1):
            if plan.preserve_original:
                orig_idx = plan.original_slide_index or plan.slide_number
                if orig_idx < 1 or orig_idx > len(src_slides):
                    raise OpcPreserveError(
                        f"Slide {plan.slide_number}: original_slide_index {orig_idx} out of range (1..{len(src_slides)})"
                    )
                preserved_indices.add(orig_idx)
                preserved_map[out_pos] = orig_idx
                _, slide_part = src_slides[orig_idx - 1]
                protected_parts.update(collect_slide_closure(zsrc, slide_part))

        pres_xml = ET.fromstring(parts["ppt/presentation.xml"])
        pres_rels_xml = ET.fromstring(parts["ppt/_rels/presentation.xml.rels"])
        ct_xml = ET.fromstring(parts["[Content_Types].xml"])

        existing_pres_rids = {el.get("Id", "") for el in pres_rels_xml.findall(f"{{{REL_NS}}}Relationship")}
        existing_ct_defaults = {el.get("Extension", "").lower() for el in ct_xml.findall(f"{{{CT_NS}}}Default")}
        existing_ct_overrides = {el.get("PartName", "") for el in ct_xml.findall(f"{{{CT_NS}}}Override")}

        # Track max sldId and sldMasterId in source presentation.xml
        max_sld_id = max(
            (int(el.get("id", "256")) for el in pres_xml.findall(f".//{{{PML_NS}}}sldId")),
            default=256,
        )
        max_master_id = max(
            (int(el.get("id", "2147483648")) for el in pres_xml.findall(f".//{{{PML_NS}}}sldMasterId")),
            default=2147483648,
        )
        max_layout_id = 2147483648
        for pname, pdata in parts.items():
            if pname.startswith("ppt/slideMasters/slideMaster") and pname.endswith(".xml"):
                mroot = ET.fromstring(pdata)
                for lid in mroot.findall(f".//{{{PML_NS}}}sldLayoutId"):
                    max_layout_id = max(max_layout_id, int(lid.get("id", "2147483648")))

        # Map original slide index -> original (rid, sld_id_int)
        orig_sld_entries: dict[int, tuple[str, str]] = {}
        sld_lst = pres_xml.find(f"{{{PML_NS}}}sldIdLst")
        if sld_lst is None:
            sld_lst = ET.SubElement(pres_xml, f"{{{PML_NS}}}sldIdLst")
        for idx, el in enumerate(sld_lst.findall(f"{{{PML_NS}}}sldId"), 1):
            orig_sld_entries[idx] = (el.get(f"{{{R_NS}}}id", ""), el.get("id", str(255 + idx)))

        # Import rebuilt slides and their transitive parts with non-colliding OPC names
        imported_slide_rids: list[str] = []
        if rebuilt_pptx is not None and Path(rebuilt_pptx).is_file():
            with zipfile.ZipFile(rebuilt_pptx, "r") as zreb:
                reb_slides = _ordered_slide_parts(zreb)
                reb_ct_root = ET.fromstring(zreb.read("[Content_Types].xml"))
                reb_overrides = {
                    el.get("PartName", "").lstrip("/"): el.get("ContentType", "")
                    for el in reb_ct_root.findall(f"{{{CT_NS}}}Override")
                }
                reb_defaults = {
                    el.get("Extension", "").lower(): el.get("ContentType", "")
                    for el in reb_ct_root.findall(f"{{{CT_NS}}}Default")
                }
                # Merge missing Default content types (e.g. mp4, png, xlsx, rels)
                for ext, ctype in reb_defaults.items():
                    if ext and ext not in existing_ct_defaults:
                        ET.SubElement(ct_xml, f"{{{CT_NS}}}Default", Extension=ext, ContentType=ctype)
                        existing_ct_defaults.add(ext)

                # Collect all parts reachable from rebuilt slides
                reb_all_parts: set[str] = set()
                for _, sp in reb_slides:
                    reb_all_parts.update(collect_slide_closure(zreb, sp))

                # Allocate non-colliding names for non-.rels parts
                part_map: dict[str, str] = {}
                for old_p in sorted(reb_all_parts):
                    if old_p.endswith(".rels"):
                        continue
                    part_map[old_p] = _allocate_part_name(old_p, occupied)

                # Copy parts & rewrite .rels + bump sldLayoutId on imported slideMasters
                imported_masters: list[str] = []
                imported_notes_masters: list[str] = []
                for old_p, new_p in part_map.items():
                    raw = zreb.read(old_p)
                    if old_p.startswith("ppt/slideMasters/slideMaster") and old_p.endswith(".xml"):
                        mroot = ET.fromstring(raw)
                        for lid in mroot.findall(f".//{{{PML_NS}}}sldLayoutId"):
                            max_layout_id += 1
                            lid.set("id", str(max_layout_id))
                        raw = ET.tostring(mroot, xml_declaration=True, encoding="UTF-8", standalone=True)
                        imported_masters.append(new_p)
                    elif old_p.startswith("ppt/notesMasters/notesMaster") and old_p.endswith(".xml"):
                        imported_notes_masters.append(new_p)
                    parts[new_p] = raw

                    # Register Content_Types override if present in rebuilt
                    if old_p in reb_overrides:
                        pname_slash = "/" + new_p
                        if pname_slash not in existing_ct_overrides:
                            ET.SubElement(ct_xml, f"{{{CT_NS}}}Override", PartName=pname_slash, ContentType=reb_overrides[old_p])
                            existing_ct_overrides.add(pname_slash)

                    old_rels = _rels_path_for(old_p)
                    if old_rels in zreb.namelist():
                        new_rels = _rels_path_for(new_p)
                        parts[new_rels] = _rewrite_rels_xml(zreb.read(old_rels), old_p, new_p, part_map)
                        occupied.add(new_rels)

                # Register imported slideMasters in presentation.xml
                master_lst = pres_xml.find(f"{{{PML_NS}}}sldMasterIdLst")
                if master_lst is None:
                    master_lst = ET.Element(f"{{{PML_NS}}}sldMasterIdLst")
                    pres_xml.insert(0, master_lst)
                for m_part in imported_masters:
                    rid = _next_rid(existing_pres_rids)
                    ET.SubElement(
                        pres_rels_xml,
                        f"{{{REL_NS}}}Relationship",
                        Id=rid,
                        Type=RT_SLIDE_MASTER,
                        Target=_rel_target_relative("ppt/presentation.xml", m_part),
                    )
                    max_master_id += 1
                    ET.SubElement(master_lst, f"{{{PML_NS}}}sldMasterId", id=str(max_master_id), **{f"{{{R_NS}}}id": rid})

                # Register notesMaster if source had none and rebuilt imported one
                if imported_notes_masters and pres_xml.find(f"{{{PML_NS}}}notesMasterIdLst") is None:
                    nm_lst = ET.Element(f"{{{PML_NS}}}notesMasterIdLst")
                    pres_xml.insert(1, nm_lst)
                    rid = _next_rid(existing_pres_rids)
                    ET.SubElement(
                        pres_rels_xml,
                        f"{{{REL_NS}}}Relationship",
                        Id=rid,
                        Type=RT_NOTES_MASTER,
                        Target=_rel_target_relative("ppt/presentation.xml", imported_notes_masters[0]),
                    )
                    ET.SubElement(nm_lst, f"{{{PML_NS}}}notesMasterId", **{f"{{{R_NS}}}id": rid})

                # Register imported slides in presentation.xml.rels
                for _, old_sp in reb_slides:
                    new_sp = part_map[old_sp]
                    rid = _next_rid(existing_pres_rids)
                    ET.SubElement(
                        pres_rels_xml,
                        f"{{{REL_NS}}}Relationship",
                        Id=rid,
                        Type=RT_SLIDE,
                        Target=_rel_target_relative("ppt/presentation.xml", new_sp),
                    )
                    imported_slide_rids.append(rid)

        # Remove dropped (replaced) source slides from presentation.xml.rels and package if not protected
        kept_orig_rids = {orig_sld_entries[idx][0] for idx in preserved_indices}
        for rel_el in list(pres_rels_xml.findall(f"{{{REL_NS}}}Relationship")):
            if rel_el.get("Type") == RT_SLIDE and rel_el.get("Id") not in kept_orig_rids and rel_el.get("Id") not in set(imported_slide_rids):
                dropped_part = _resolve_target("ppt/presentation.xml", rel_el.get("Target", ""))
                pres_rels_xml.remove(rel_el)
                if dropped_part not in protected_parts:
                    parts.pop(dropped_part, None)
                    parts.pop(_rels_path_for(dropped_part), None)
                    for ov in list(ct_xml.findall(f"{{{CT_NS}}}Override")):
                        if ov.get("PartName") == "/" + dropped_part:
                            ct_xml.remove(ov)

        # Rebuild <p:sldIdLst> in exact plan order
        for old_el in list(sld_lst):
            sld_lst.remove(old_el)
        reb_iter = iter(imported_slide_rids)
        for plan in plans:
            if plan.preserve_original:
                orig_idx = plan.original_slide_index or plan.slide_number
                rid, sld_id_val = orig_sld_entries[orig_idx]
                ET.SubElement(sld_lst, f"{{{PML_NS}}}sldId", id=sld_id_val, **{f"{{{R_NS}}}id": rid})
            else:
                try:
                    rid = next(reb_iter)
                except StopIteration as exc:
                    raise OpcPreserveError("Rebuilt slide count does not match non-preserved plan count") from exc
                max_sld_id += 1
                ET.SubElement(sld_lst, f"{{{PML_NS}}}sldId", id=str(max_sld_id), **{f"{{{R_NS}}}id": rid})

        parts["ppt/presentation.xml"] = ET.tostring(pres_xml, xml_declaration=True, encoding="UTF-8", standalone=True)
        parts["ppt/_rels/presentation.xml.rels"] = ET.tostring(pres_rels_xml, xml_declaration=True, encoding="UTF-8", standalone=True)
        parts["[Content_Types].xml"] = ET.tostring(ct_xml, xml_declaration=True, encoding="UTF-8", standalone=True)

        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for pname in sorted(parts.keys()):
                zout.writestr(pname, parts[pname])

    return verify_preserved_closure(src_path, out_path, preserved_map)
