#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Merge independent runs from audit-horizon-effects into a per-instruction ledger."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re


def compare_log(path):
    if not path.exists():
        return {}
    result = {}
    case = None
    pattern = re.compile(r"(\d+)/(\d+) differing ticks; first=(-?\d+) input=(\d+) "
                         r"start/stop=(\d+) emit=(\d+) mask=(\d+) trigger=(\d+) grips=(\d+)")
    for line in path.read_text().splitlines():
        if line.startswith("=== RUN   TestHorizonEffectTrace/"):
            _, _, preset, name = line.split("/", 3)
            case = (preset, name)
        elif match := pattern.search(line):
            if case is None or case in result:
                raise ValueError(f"unattributed comparison in {path}")
            result[case] = tuple(map(int, match.groups()))
    return result


def write_csv(path, headers, rows):
    with path.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(headers)
        writer.writerows(rows)


def research_index():
    """Map the RVAs explicitly cited in the research notes to their sections."""
    index = []
    folder = Path(__file__).resolve().parents[2] / "docs" / "research"
    addresses = re.compile(r"\b([12][0-9a-f]{5})\b(?:[–-]\b([12][0-9a-f]{5})\b)?")
    for path in sorted(folder.glob("horizon-*.md")):
        anchor = ""
        for line in path.read_text().splitlines():
            if line.startswith("#"):
                anchor = re.sub(r"[^\w -]", "", line.lstrip("# ").lower()).replace(" ", "-")
            for code in re.findall(r"`([^`]+)`", line):
                for first, last in addresses.findall(code):
                    index.append((int(first, 16), int(last or first, 16), f"{path.name}#{anchor}"))
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--require-comparisons", action="store_true")
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    evidence = {}
    checks = []
    routines = defaultdict(Counter)
    manifest = {}
    engine_hash = None
    inventory = None
    for run in args.runs:
        calls = (run / "calls.csv").read_bytes()
        if inventory is not None and inventory != calls:
            raise ValueError(f"inconsistent runtime call inventory in {run}")
        inventory = calls
        compared = compare_log(run / "comparison.log")
        for path in sorted(run.glob("*/conditions.csv")):
            preset, grips = path.parent.name.rsplit("-", 1)
            inputs = json.loads((path.parent / "inputs.json").read_text())
            archive = manifest.setdefault(inputs["game"], {}).setdefault(preset, inputs["archive_sha256"])
            if archive != inputs["archive_sha256"]:
                raise ValueError(f"inconsistent stock archive in {path}")
            if engine_hash is not None and engine_hash != inputs["engine_sha256"]:
                raise ValueError(f"inconsistent Windows engine in {path}")
            engine_hash = inputs["engine_sha256"]
            with path.open() as f:
                rows = list(csv.DictReader(f))
            ids = {int(r["site_rva"], 16) for r in rows}
            if evidence and ids != set(evidence):
                raise ValueError(f"inconsistent site inventory in {path}")
            for r in rows:
                pc = int(r["site_rva"], 16)
                identity = (r["routine_rva"], r["site_rva"], r["instruction"], r["jump_target_rva"])
                previous, witness = evidence.setdefault(pc, (identity, ["", ""]))
                if previous != identity:
                    raise ValueError(f"inconsistent instruction at {pc:x}")
                for value, key in enumerate(("first_case_false", "first_case_true")):
                    if r[key] and not witness[value]:
                        witness[value] = f"{run.name}/{inputs['game']}/{preset}/{grips}/{r[key]}"
            for name, ticks in inputs["motor_ticks"].items():
                row = compared.get((preset, name))
                if row is None and args.require_comparisons:
                    raise ValueError(f"missing completed Go comparison for {preset}/{name} in {run}")
                if row is not None and row[1] != ticks:
                    raise ValueError(f"tick count mismatch for {name} in {run}")
                if row is None:
                    checks.append((run.name, inputs["game"], preset, grips, name, ticks, *([""] * 8)))
                else:
                    diff, _, first, accept, mode, emit, mask, trigger, grip = row
                    checks.append((run.name, inputs["game"], preset, grips, name, ticks,
                                   diff, first, accept, mode, emit, mask, trigger, grip))
    out = args.destination
    if not evidence:
        parser.error("no condition tables found")
    (out / "calls.csv").write_bytes(inventory)
    counts = defaultdict(Counter)
    sites = []
    index = research_index()
    def notes(address):
        return " ".join(sorted({section for first, last, section in index if first <= address <= last}))

    for address, (identity, witnesses) in sorted(evidence.items()):
        owner, _, op, _ = identity
        category = "jump" if op.startswith("j") else "move" if op.startswith("cmov") else "set"
        observed = sum(bool(w) for w in witnesses)
        counts[category][observed] += 1
        routines[owner][observed] += 1
        sites.append((*identity, observed, *witnesses, notes(address)))
    write_csv(out / "conditions.csv",
              ("routine_rva", "site_rva", "instruction", "jump_target_rva",
               "outcomes_observed", "first_false_witness", "first_true_witness", "cited_sections"), sites)
    # Include leaf routines with no conditional instructions.
    owners = {r["runtime_routine_rva"] for r in csv.DictReader(inventory.decode().splitlines())}
    write_csv(out / "routines.csv", ("routine_rva", "neither", "one", "both", "cited_sections"),
              ((r, *(routines[r][i] for i in range(3)), notes(int(r, 16))) for r in sorted(owners)))
    write_csv(out / "comparisons.csv",
              ("run", "game", "preset", "grips", "case", "ticks", "differing_ticks", "first_tick",
               "accept", "mode", "emit", "mask", "trigger", "grip_samples"), checks)
    summary = dict(engine_sha256=engine_hash, routines=len(owners), sites=len(sites), outcomes_by_kind=counts,
                   game_archives=manifest, comparisons=sum(r[6] != "" for r in checks),
                   compared_ticks=sum(r[5] for r in checks if r[6] != ""),
                   differing_comparisons=sum(isinstance(r[6], int) and r[6] > 0 for r in checks),
                   differing_ticks=sum(r[6] for r in checks if isinstance(r[6], int)))
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
