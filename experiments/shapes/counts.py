#!/usr/bin/env python3
"""Count how much of each resource workloads ask for, and which attributes they set.

    python3 experiments/shapes/counts.py         # reads data/shapes.csv.gz, writes results/

Every count is given as workloads and as repositories with at least one such workload.
A value is counted only when the manifest states it; assumed counts are left out.
"""

import argparse
import csv
import gzip
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from shape import DURATIONS, bin_cores, bin_count, bin_duration, bin_memory  # noqa: E402

ALL = "(all)"
csv.field_size_limit(1 << 30)

COUNT_BINS = ["1", "2"] + [f"{2 ** i + 1}-{2 ** (i + 1)}" for i in range(1, 10)] + ["1025+"]
MEMORY_BINS = [f"<={g}G" for g in (1, 2, 4, 8, 16, 32, 64, 128, 256)] + [">256G"]
DURATION_BINS = [name for _, name in DURATIONS] + [">7d"]
RESOURCES = {  # column -> (bins, how to bin a value)
    "groups": (COUNT_BINS, lambda v: bin_count(int(v))),
    "tasks": (COUNT_BINS, lambda v: bin_count(int(v))),
    "cores": (["<1"] + COUNT_BINS, bin_cores),
    "gpus": (COUNT_BINS, lambda v: bin_count(int(v))),
    "memory_mib": (MEMORY_BINS, bin_memory),
    "duration": (DURATION_BINS, bin_duration),
    "array_count": (COUNT_BINS, lambda v: bin_count(int(v))),
}
VALUES = ["namespace", "queue", "priority_class", "scheduler_name", "runtime_class",
          "node_selector", "tolerations", "accelerators", "volumes", "image_access"]
SEVERAL = set(VALUES) - {"namespace", "queue"}       # columns that hold a list


class Tally:
    """Workloads and distinct repositories per key."""

    def __init__(self):
        self.workloads, self.repos = Counter(), defaultdict(set)

    def add(self, key, repos):
        self.workloads[key] += 1
        self.repos[key].update(repos)

    def get(self, key):
        return self.workloads[key], len(self.repos[key])


def write(out, name, header, rows):
    with open(os.path.join(out, name), "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    print(f"  {name}: {len(rows):,} rows", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--shapes", default=os.path.join(HERE, "data", "shapes.csv.gz"))
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--min-repos", type=int, default=5, help="attribute values kept")
    args = ap.parse_args()

    totals, bins, stated, attrs, values = Tally(), Tally(), Tally(), Tally(), Tally()
    with gzip.open(args.shapes, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            repos = row["repos"].split()
            for k in (row["kind"], ALL):
                totals.add(k, repos)
                for field, (_, to_bin) in RESOURCES.items():
                    value = float(row[field]) if row[field] else 0
                    if value > 0:
                        stated.add((k, field), repos)
                        bins.add((k, field, to_bin(value)), repos)
                for name in row["attributes"].split():
                    attrs.add((k, name), repos)
                for field in VALUES:
                    found = row[field].split() if field in SEVERAL else [row[field]]
                    for value in found:
                        if value:
                            values.add((k, field, value), repos)

    kinds = [k for k, _ in totals.workloads.most_common()]
    os.makedirs(args.out, exist_ok=True)
    pct = lambda n, total: round(100 * n / total, 2) if total else 0
    rows = []
    for k in kinds:
        workloads, repos = totals.get(k)
        for field, (names, _) in RESOURCES.items():
            w, r = stated.get((k, field))
            rows.append([k, field, "(stated)", w, r, pct(w, workloads), pct(r, repos)])
            for name in names:
                w, r = bins.get((k, field, name))
                rows.append([k, field, name, w, r, pct(w, workloads), pct(r, repos)])
    write(args.out, "resource_counts.csv",
          ["kind", "resource", "range", "workloads", "repos", "workload_pct", "repo_pct"], rows)

    rows = []
    for k in kinds:
        workloads, repos = totals.get(k)
        for (kk, name) in sorted(attrs.workloads, key=lambda key: -len(attrs.repos[key])):
            if kk == k:
                w, r = attrs.get((k, name))
                rows.append([k, name, w, r, pct(w, workloads), pct(r, repos)])
    write(args.out, "attributes.csv",
          ["kind", "attribute", "workloads", "repos", "workload_pct", "repo_pct"], rows)

    rows = []
    for key in sorted(values.workloads, key=lambda key: (kinds.index(key[0]), key[1], -len(values.repos[key]))):
        w, r = values.get(key)
        if r >= args.min_repos:
            workloads, repos = totals.get(key[0])
            rows.append([*key, w, r, pct(w, workloads), pct(r, repos)])
    write(args.out, "attribute_values.csv",
          ["kind", "attribute", "value", "workloads", "repos", "workload_pct", "repo_pct"], rows)


if __name__ == "__main__":
    main()
