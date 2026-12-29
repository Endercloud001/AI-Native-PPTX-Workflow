"""Search the bundled icon library and emit portable, recolored SVG groups."""
import argparse
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "templates/icons/index.json"


def search(rows, query, limit):
    terms = set(query.lower().replace("-", " ").split())

    def score(row):
        words = (row["en"] + " " + row["zh"] + " " + row["category"]).lower().split()
        name = Path(row["path"]).stem
        return (sum(term in words or (not term.isascii() and term in row["zh"]) for term in terms),
                query.lower() == name or name in terms, -len(name))

    return [row for row in sorted(rows, key=score, reverse=True) if score(row)[0]][:limit]


def embed(path, size, color):
    svg = ET.parse(path).getroot()
    width = float(svg.attrib["viewBox"].split()[2])
    group = ET.Element("g", {"data-icon": f"chunk-filled/{path.stem}", "transform": f"scale({size / width:g})"})
    for node in svg:
        node.tag = node.tag.split("}")[-1]
        node.set("fill", color)
        group.append(node)
    return ET.tostring(group, encoding="unicode")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    find = commands.add_parser("search")
    find.add_argument("query")
    find.add_argument("--limit", type=int, default=6)
    find.add_argument("--json", action="store_true")
    insert = commands.add_parser("embed")
    insert.add_argument("path", type=Path)
    insert.add_argument("--size", type=int, default=40)
    insert.add_argument("--color", default="#000000")
    args = parser.parse_args()
    rows = json.loads(INDEX.read_text(encoding="utf-8"))
    if args.action == "search":
        if args.limit < 1:
            parser.error("expected a positive limit")
        hits = search(rows, args.query, args.limit)
        print(json.dumps(hits, ensure_ascii=False) if args.json else "\n".join(r["path"] for r in hits))
    else:
        if args.size <= 0 or not re.fullmatch("#[a-fA-F0-9]{6}", args.color):
            parser.error("expected a positive size and #RRGGBB color")
        if args.path.resolve() not in {ROOT / row["path"] for row in rows}:
            parser.error("expected an indexed SVG path")
        print(embed(args.path, args.size, args.color))


if __name__ == "__main__":
    main()
