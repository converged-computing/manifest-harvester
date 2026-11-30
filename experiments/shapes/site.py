#!/usr/bin/env python3
"""Write docs/data/shapes.json, the data behind the Shapes tab of docs/index.html, from results/.

    python3 experiments/shapes/site.py
"""

import argparse
import csv
import datetime
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ALL = "(all)"


def table(results, name):
    with open(os.path.join(results, name), encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def num(text):
    if text in ("", None):
        return None
    value = float(text)
    return int(value) if value == int(value) else value


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results", default=os.path.join(HERE, "results"))
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "docs", "data", "shapes.json"))
    ap.add_argument("--top", type=int, default=15, help="motifs kept per kind and level")
    ap.add_argument("--min-repos", type=int, default=15, help="images kept")
    ap.add_argument("--min-kind-repos", type=int, default=20, help="kinds compared with each other")
    args = ap.parse_args()

    with open(os.path.join(args.results, "summary.json"), encoding="utf-8") as handle:
        summary = json.load(handle)
    kinds = list(summary["kinds"])
    compared = [k for k in kinds if k != ALL and summary["kinds"][k]["repos"] >= args.min_kind_repos]

    motifs = {}
    for level in ("binned", "neutral"):
        motifs[level] = {k: [] for k in kinds}
        rows = sorted(table(args.results, f"motifs_{level}.csv"), key=lambda r: -float(r["repo_share_pct"]))
        for r in rows:
            entry = motifs[level][r["kind"]]
            if len(entry) < args.top and float(r["repo_share_pct"]) > 0:
                entry.append([r["motif"], num(r["repo_share_pct"]), num(r["repos"]), num(r["workloads"])])
    topology = {}
    for r in table(args.results, "motifs_topology.csv"):
        topology.setdefault(r["kind"], []).append([r["motif"], num(r["repo_share_pct"]), num(r["repos"])])
    for k in topology:
        topology[k] = sorted(topology[k], key=lambda t: -t[1])[:args.top]

    fields = {k: {} for k in kinds}
    for r in table(args.results, "fields_by_kind.csv"):
        fields[r["kind"]][r["field"]] = {k: num(r[k]) for k in
                                         ("repo_share_pct", "p25", "p50", "p75", "p90")}

    similarity = [{"a": r["a"], "b": r["b"], "resources": num(r["js_neutral"]),
                   "duration": num(r["js_duration"]), "shared": num(r["shared_neutral_motifs"])}
                  for r in table(args.results, "kind_similarity.csv")
                  if r["a"] in compared and r["b"] in compared]

    distinctive = {k: [] for k in kinds}
    for r in table(args.results, "kind_distinctive.csv"):
        if len(distinctive[r["kind"]]) < 8:
            distinctive[r["kind"]].append([r["motif"], num(r["repos"]), num(r["repo_share_pct"]),
                                           num(r["other_kinds_share_pct"])])

    tokens = [[r["token"], num(r["repos"]), num(r["workloads"]), r["top_motif"], num(r["top_motif_pct"]),
               num(r["js_from_all_workloads"]), num(r["gpu_pct"]), r["top_kind"], num(r["median_groups"]),
               num(r["median_cores"]), num(r["median_memory_mib"])]
              for r in table(args.results, "tokens.csv") if int(r["repos"]) >= args.min_repos]
    kept = {t[0] for t in tokens}
    neighbours = {r["token"]: [[r[f"neighbour{i}"], num(r[f"js{i}"])] for i in range(1, 6) if r[f"neighbour{i}"]]
                  for r in table(args.results, "token_neighbours.csv") if r["token"] in kept}
    by_kind = {}
    for r in table(args.results, "token_by_kind.csv"):
        if r["token"] in kept:
            by_kind.setdefault(r["token"], []).append(
                [r["kind"], num(r["repos"]), r["top_motif"], num(r["top_motif_pct"])])

    resources = {k: {} for k in kinds}
    for r in table(args.results, "resource_counts.csv"):
        entry = resources[r["kind"]].setdefault(r["resource"], {"stated": [0, 0], "bins": []})
        pair = [num(r["workloads"]), num(r["repos"])]
        if r["range"] == "(stated)":
            entry["stated"] = pair
        else:
            entry["bins"].append([r["range"], *pair])
    attributes = {k: [] for k in kinds}
    for r in table(args.results, "attributes.csv"):
        attributes[r["kind"]].append([r["attribute"], num(r["workloads"]), num(r["repos"])])
    values = {k: {} for k in kinds}
    for r in table(args.results, "attribute_values.csv"):
        rows = values[r["kind"]].setdefault(r["attribute"], [])
        if len(rows) < args.top:
            rows.append([r["value"], num(r["workloads"]), num(r["repos"])])

    data = {"generated": datetime.date.today().isoformat(), "shapes": summary["shapes"],
            "files": summary["files"], "repos": summary["repos"], "kinds": summary["kinds"],
            "compared": compared, "motifs": motifs, "topology": topology, "fields": fields,
            "similarity": similarity, "distinctive": distinctive, "tokens": tokens,
            "neighbours": neighbours, "by_kind": by_kind, "resources": resources,
            "attributes": attributes, "values": values, "min_repos": args.min_repos,
            "min_kind_repos": args.min_kind_repos}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(data, handle, separators=(",", ":"))
    print(f"wrote {os.path.relpath(args.out)} ({os.path.getsize(args.out) // 1024} KB, "
          f"{len(tokens)} images, {len(compared)} kinds compared)")


if __name__ == "__main__":
    main()
