"""Recompute a blocked factorial trial. Synthetic results never authorize rollout."""
import argparse
from collections import Counter, defaultdict
from itertools import product
import json
from pathlib import Path
from statistics import mean, median


def union(intervals):
    end = total = 0
    for a, b in sorted(intervals):
        if a < 0 or b < a:
            raise ValueError("Invalid interval")
        total += max(0, b-max(a, end))
        end = max(b, end)
    return total


def gain(base, new):
    return (base-new)/base if base > 0 else None


def sample(count=24):
    if count not in (24, 72, 120):
        raise ValueError("Use 1, 3 or 5 complete blocks")
    return [dict(model=model, task=task, repeat=r, early=e, cards=d, candidate="fixed",
                 skeleton=task, duties=[task], host="fixture", font="fixture", status="ok",
                 first_view=5 if e else 25, outline=20, gate1=30, first_image=True,
                 coverage=.8 if e else .6, final=1, planned=10, answers=[i<6+d for i in range(10)],
                 layout=12, red_line=False, selection=80 if e else 100, verdicts=["yes","yes"],
                 intervals=[[0,100],[80,110+8*d]], user_wait=[[0,10]], tool_wait=[[50,70]],
                 cache="warm" if r%2 else "cold", human_minutes=4, uncached_tokens=200, output_tokens=32,
                 images_cost=.05, bill=.12, lookup_before=10, lookup_after=8, net_before=100,
                 net_after=105, quality_before=85, quality_after=85)
            for r,model,task,e,d in product(range(count//24), ("weak","other"),
                                         ("toc","nav","lab"), (0,1), (0,1))]


def evaluate(rows, pretest=0):
    expected = sample(len(rows))
    fields = ("model", "task", "repeat", "early", "cards")
    def identities(data):
        return Counter(tuple(r[k] for k in fields) for r in data)
    if identities(rows) != identities(expected):
        raise ValueError("Missing, duplicate or non-independent trial cells")
    controls, buckets = {}, defaultdict(list)
    missing = completed = 0
    disagreements, incomplete, costs = [], [], defaultdict(Counter)
    for r in rows:
        key = tuple(r[k] for k in fields)
        fixed = tuple(r[f] for f in ("candidate","skeleton","duties","font","host","cache","planned"))
        if (fixed != controls.setdefault(key[:3], fixed) or r["first_view"] >= r["gate1"]
                or (r["first_view"] < r["outline"]) != bool(r["early"])):
            raise ValueError(f"Unpaired inputs or wrong viewing time: {key}")
        ok = r["status"] == "ok" and r["first_image"] is True
        completed += int(ok)
        n = r["planned"]
        answers = r["answers"]
        if n <= 0 or len(answers) > n or not 0 <= r["coverage"] <= 1:
            raise ValueError("Invalid question or page denominator")
        missing += n - sum(type(a) is bool for a in answers)
        if len(set(r["verdicts"])) > 1:
            disagreements.append([key, r["verdicts"], r.get("arbitration")])
        wall, wait = union(r["intervals"]), union(r["user_wait"])
        if union(r["intervals"] + r["user_wait"]) != wall:
            raise ValueError("User wait outside wall time")
        if (not ok or r["layout"] is None or r["final"] != 1 or r["red_line"]
                or len(r["verdicts"]) != 2 or wall <= wait or r["selection"] <= 0
                or (r.get("arbitration") if len(set(r["verdicts"])) > 1 else r["verdicts"][0]) != "yes"):
            incomplete.append(key)
        costs[r["cache"]].update(wall=wall, user_wait=wait, tool_wait=union(r["tool_wait"]),
                                  net=wall-wait, **{k:r[k] for k in ("human_minutes", "uncached_tokens",
                                                                   "output_tokens","images_cost","bill")})
        group = f'{r["model"]}:{r["early"]}:{r["cards"]}'
        buckets[group].append(dict(coverage=r["coverage"] if ok else 0, selection=r["selection"],
            accuracy=sum(a is True for a in answers)/n if ok else 0, layout=r["layout"],
            net=wall-wait, completed=ok))
    cells = {}
    for group, batch in buckets.items():
        # Equal task counts and planned questions in each complete block.
        cell = {k:mean(b[k] for b in batch) for k in ("coverage","selection","accuracy","net")}
        layouts = [b["layout"] for b in batch if b["layout"] is not None]
        cells[group] = dict(cell, layout=median(layouts) if layouts else None, attempts=len(batch),
                            completed=sum(b["completed"] for b in batch),
                            net_range=[min(b["net"] for b in batch), max(b["net"] for b in batch)])
    complete = not incomplete and not missing
    early = cards = burden = complete
    if complete:
        for model, d in product(("weak","other"), (0,1)):
            late, first = (cells[f"{model}:{e}:{d}"] for e in (0,1))
            delta = first["coverage"]-late["coverage"]
            early &= (delta >= 0 and gain(late["selection"], first["selection"]) >= .2
                      if pretest >= .9 else round(delta, 8) >= .2)
        for e in (0,1):
            off, on = (cells[f"weak:{e}:{d}"] for d in (0,1))
            cards &= (round(on["accuracy"] - off["accuracy"],8) >= (.1 if e else 0)
                      and on["layout"] >= off["layout"] and on["net"] <= 1.1*off["net"])
        burden = all((gain(r["lookup_before"], r["lookup_after"]) or 0) >= .2
                     and r["net_before"] > 0 and r["net_after"] <= 1.05*r["net_before"]
                     and r["quality_after"] >= r["quality_before"] for r in rows)
    return dict(attempts=len(rows), completed=completed, missing_questions=missing, cells=cells,
                failures=Counter(r["status"] for r in rows if r["status"]!="ok"), costs=costs,
                disagreements=disagreements, incomplete=incomplete, complete_evidence=complete,
                criteria=dict(early=early, cards=cards, burden=burden),
                long_plan=3*2*5, rollout=False, conclusion="Method only. Real effects pending.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path)
    parser.add_argument("--count", type=int, default=24, choices=[24,72,120])
    parser.add_argument("--pretest", type=float, default=0)
    args = parser.parse_args()
    rows = json.loads(args.records.read_bytes()) if args.records else sample(args.count)
    print(json.dumps(evaluate(rows, args.pretest), indent=2))
