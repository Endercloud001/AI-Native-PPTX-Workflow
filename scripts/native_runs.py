"""DrawingML text runs and the native minimum point sizes by role."""

MIN_PT = {"title": 18, "source": 9, "page_number": 9}


def iter_native_runs(slide_element):
    """Yield nonblank runs, including grouped text, fields and table cells."""
    from pptx.oxml.ns import qn

    for shape in slide_element.iter(qn("p:sp"), qn("p:graphicFrame")):
        identity = shape.find(f"*/{qn('p:cNvPr')}")
        index = 0
        for paragraph in shape.iter(qn("a:p")):
            defaults = paragraph.find(f"{qn('a:pPr')}/{qn('a:defRPr')}")
            for run in paragraph.iterchildren(qn("a:r"), qn("a:fld")):
                index += 1
                text = run.findtext(qn("a:t"), "").strip()
                if not text:
                    continue
                props = dict(defaults.attrib) if defaults is not None else {}
                explicit = run.find(qn("a:rPr"))
                if explicit is not None:
                    props.update(explicit.attrib)
                yield {
                    "shape_id": int(identity.get("id")),
                    "shape_name": identity.get("name"),
                    "run_index": index,
                    "text": text,
                    "font_pt": int(props["sz"]) / 100 if "sz" in props else None,
                    "bold": props.get("b") in ("1", "true"),
                }
