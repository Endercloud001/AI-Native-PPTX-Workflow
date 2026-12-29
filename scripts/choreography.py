"""Compile slide choreography into native group effects without changing SVG order."""


def compile_groups(choreography, anchors=None):
    """Stage zero is static. Each beat begins a click and may share that click."""
    visible = set(choreography["stage_0_visible"])
    targets = set(visible)
    groups = {}
    order = 0
    for index, beat in enumerate(choreography["beats"], 1):
        if beat["beat"] != index:
            raise ValueError(f"expected consecutive beat {index}")
        rows = []
        if swap := beat.get("swap_in_place"):
            old = swap["out"]
            if old not in visible:
                raise ValueError(f"beat {index}: cannot replace invisible {old}")
            visible.remove(old)
            rows.append((old, {"effect": "exit_fade"}))
            incoming = [swap["in"]]
        else:
            incoming = beat["groups"]
        effect = {"effect": beat.get("effect", "entrance_wipe" if swap else "entrance_fade")}
        for key in ("effect_options", "after_effect"):
            if key in beat:
                effect[key] = beat[key]
        for name in incoming:
            if name in targets:
                raise ValueError(f"beat {index}: duplicate entrance for {name}")
            targets.add(name)
            visible.add(name)
            rows.append((name, effect))
        for offset, (name, config) in enumerate(rows):
            order += 1
            groups.setdefault(name, {"effects": []})["effects"].append(
                dict(config, order=order, trigger="with-previous" if offset else "on-click"))
    if anchors is not None:
        invalid = sorted(name for name in targets if anchors.count(name) != 1)
        if invalid:
            raise ValueError(f"missing or ambiguous top-level SVG targets: {invalid}")
    return groups


def expected_events(choreography):
    """Ordered [click, SVG id, preset class] rows for comparison with native playback."""
    rows = []
    for beat in choreography["beats"]:
        n = beat["beat"]
        if swap := beat.get("swap_in_place"):
            rows.extend([[n, swap["out"], "exit"], [n, swap["in"], "entr"]])
        else:
            rows.extend([n, name, "entr"] for name in beat["groups"])
    return rows
