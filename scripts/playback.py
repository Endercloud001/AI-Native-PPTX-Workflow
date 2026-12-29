"""Bind click targets to native slide geometry and compare settled WPS frames."""
from PIL import Image, ImageChops


class Beat(dict):
    """Primary targets must change. A previous effect may also settle here."""

    def __init__(self):
        super().__init__()
        self.deferred = {}


def check_steps(paths, beats):
    """Require each target to change and reject changes outside the current beat."""
    if len(paths) != len(beats) + 1:
        raise ValueError("missing or extra playback frames")
    previous = previous_change = None
    for k, path in enumerate(paths):
        with Image.open(path) as image:
            if image.format != "PNG" or (previous and image.size != previous.size):
                raise ValueError("invalid playback frame geometry")
            current = image.convert("RGB")
        if previous is not None:
            diff = ImageChops.difference(previous, current)
            r, g, b = diff.split()
            mask = ImageChops.lighter(r, ImageChops.lighter(g, b))
            w, h = current.size
            # The window may include black bars (e.g. 2560x1600 on a 16:9 deck).
            sw, sh = min(w, h*16/9), min(h, w*9/16)
            def rect(box):
                x, y, right, bottom = box
                return (round((w-sw)/2+x*sw), round((h-sh)/2+y*sh),
                        round((w-sw)/2+right*sw), round((h-sh)/2+bottom*sh))

            # Use the same half-open bounds for cropping and clearing pixels.
            extra = mask.copy()
            beat = beats[k-1]
            deferred = beat.deferred if isinstance(beat, Beat) else {}
            for name, box in beat.items():
                if not mask.crop(rect(box)).getbbox():
                    raise ValueError(f"step {k}: missing change in {name}")
                extra.paste(0, rect(box))
            for future in beats[k:]:
                for name, box in future.items():
                    if extra.crop(rect(box)).getbbox():
                        raise ValueError(f"step {k}: EARLY_REVEAL {name}")
            # Allow a narrow antialiasing fringe around native bounds.
            pad = max(2, round(sw*.005))
            def padded(box):
                x, y, right, bottom = rect(box)
                return (max(0, x-pad), max(0, y-pad), min(w, right+pad), min(h, bottom+pad))

            for box in beat.values():
                extra.paste(0, padded(box))
            # A deferred group may contain large gaps. Even in the fringe only
            # pixels changed on the preceding click can settle as hide/dim.
            if previous_change is not None:
                for box in deferred.values():
                    region = padded(box)
                    extra.paste(0, region, previous_change.crop(region))
            if not beats[k-1] or extra.getbbox():
                raise ValueError(f"step {k}: unexpected change {extra.getbbox()}")
            previous_change = mask.point(lambda value: 255 if value else 0)
        previous = current


def evidence_files(report):
    """Only deterministic render-relative paths enter review or a Gate 2 archive."""
    proof = report.get("playback")
    if proof is None:
        return {}
    rid = report["render_id"]
    if (proof["pptx_sha256"] != report["pptx_sha256"] or report["renderer"] != "wps_com"
            or proof["path"] != f"{rid}/allsteps.png"):
        raise ValueError("Wrong WPS playback package or render")
    files = {proof["path"]: proof["sha256"]}
    previous = -1
    order = []
    step = 0
    for frame in proof["frames"]:
        n = frame["slide_number"]
        if not order or n != order[-1]:
            order.append(n)
            step = 0
        path = f"{rid}/slide_{n:02d}/step_{step:02d}.png"
        if (frame["path"] != path or frame["step"] != step or frame["monotonic_ns"] <= previous):
            raise ValueError("Wrong playback path, sequence or clock")
        previous = frame["monotonic_ns"]
        files[path] = frame["sha256"]
        step += 1
    if order != [p["slide_number"] for p in report["pages"]]:
        raise ValueError("Missing playback pages")
    return files


def check_files(out, report):
    """Check current bytes at publication and again during final coverage."""
    from scripts.project_io import file_digest
    for name, sha in evidence_files(report).items():
        if file_digest(out / name) != sha:
            raise ValueError(f"Changed playback file: {name}")
