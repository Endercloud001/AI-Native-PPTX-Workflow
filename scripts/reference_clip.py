"""Bake compound clipping into the reference image only, preserving its native crop."""
import base64
from io import BytesIO
import re

from PIL import Image, ImageChops

from scripts.ppt_master_runtime import ensure_ppt_master_on_path
from scripts.svg_media import DATA_IMG_RE, decode_inline_image


def prepare_clips(root):
    clips = {node.get("id"): node for node in root.iter("{*}clipPath")}
    baked = set()
    for image in root.iter("{*}image"):
        ref = re.fullmatch(r"url\(#([^)]+)\)", image.get("clip-path", ""))
        if not ref or ref[1] not in clips:
            continue
        clip = clips[ref[1]]
        parent = image.getparent()
        if parent is root or not parent.tag.endswith("}svg") or len(clip) != 1:
            continue
        path = clip[0]
        if not path.tag.endswith("}path") or len(re.findall("[mM]", path.get("d", ""))) < 2:
            continue
        if (any(n.get("transform") or n.get("style") for n in (clip, path, image))
                or image.get("preserveAspectRatio") != "none"
                or clip.get("clipPathUnits", "userSpaceOnUse") != "userSpaceOnUse"):
            raise ValueError("REFERENCE_CONVERSION: unsupported compound clip. Use verified reference_export.")
        _bake(image, path)
        del image.attrib["clip-path"]
        parent.attrib.pop("data-pptx-crop", None)
        baked.add(clip)
    for clip in baked:
        if not any(n.get("clip-path") == f"url(#{clip.get('id')})" for n in root.iter()):
            clip.getparent().remove(clip)


def _bake(image, path):
    import pathops
    ensure_ppt_master_on_path()
    from svg_to_pptx.drawingml.paths import parse_svg_path, svg_path_to_absolute, path_commands_to_pathops

    commands = svg_path_to_absolute(parse_svg_path(path.get("d")))
    shape = path_commands_to_pathops(commands, pathops)
    if path.get("clip-rule", path.getparent().get("clip-rule")) == "evenodd":
        shape.fillType = pathops.FillType.EVEN_ODD
    key = "href" if image.get("href") else "{http://www.w3.org/1999/xlink}href"
    match = DATA_IMG_RE.fullmatch(image.get(key, ""))
    if not match:
        raise ValueError("REFERENCE_CONVERSION: compound clip requires embedded raster")
    with Image.open(BytesIO(decode_inline_image(match[2]))) as source:
        rgba = source.convert("RGBA")
    x, y, w, h = (float(image.get(k, 0)) for k in ("x", "y", "width", "height"))
    xs = [x + (i+.5)*w/rgba.width for i in range(rgba.width)]
    ys = [y + (j+.5)*h/rgba.height for j in range(rgba.height)]
    mask = Image.frombytes("L", rgba.size, bytes(255 * shape.contains((u, v)) for v in ys for u in xs))
    rgba.putalpha(ImageChops.multiply(mask, rgba.getchannel("A")))
    if not rgba.getbbox():
        raise ValueError("REFERENCE_CONVERSION: empty compound clip. Use verified reference_export.")
    output = BytesIO()
    rgba.save(output, format="PNG")
    image.set(key, "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii"))

