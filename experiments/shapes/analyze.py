#!/usr/bin/env python3
"""Count shape motifs and compare them across workload kinds and across the images they run.

    python3 experiments/shapes/analyze.py        # reads data/shapes.csv.gz, writes results/

Counts are given two ways. "workloads" counts workload documents. "repo weight" gives
every repository one vote per kind, split evenly over its workloads of that kind, so a
repository with hundreds of generated manifests counts the same as one with a single
manifest. A file copied verbatim into many repositories counts as at most one repository.

Motifs come at three levels: topology, binned (the jobspec tree with bucketed counts),
and neutral (bucketed totals of groups, tasks, cores and GPUs). The neutral key has the
same form as in jobscript-harvester, so the two corpora can be compared motif by motif;
it adds cores[<1] for requests below one core, which batch scripts cannot make.
"""

import argparse
import csv
import gzip
import json
import math
import os
import statistics
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from shape import NONE, bin_cores, bin_count  # noqa: E402

ALL = "(all)"
csv.field_size_limit(1 << 30)


def load(path):
    rows = []
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            row.pop("jobspec")
            row["repos"] = row["repos"].split()
            for field in ("groups", "tasks", "cores", "gpus", "memory_mib", "duration"):
                row[field] = float(row[field]) if row[field] else None
            rows.append(row)
    return rows


def kinds_of(rows):
    """Kinds ordered by how many workloads they have."""
    return [k for k, _ in Counter(r["kind"] for r in rows).most_common()]


def add_weights(rows, kinds):
    """Per row: repository weight, each (repo, kind) summing to 1. Returns repos per kind."""
    per_repo = Counter()
    for row in rows:
        for repo in row["repos"]:
            per_repo[repo, row["kind"]] += 1
    for row in rows:
        # A file copied verbatim into many repositories counts as at most one.
        row["weight"] = min(1.0, sum(1.0 / per_repo[repo, row["kind"]] for repo in row["repos"]))
        row["neutral"] = neutral_key(row)
    totals = {k: sum(1 for (_, kk) in per_repo if kk == k) for k in kinds}
    totals[ALL] = sum(totals.values())
    return totals


def neutral_key(row):
    """Totals only, in the same form as the jobscript corpus's neutral key."""
    if row["binned"] == NONE:
        return NONE

    def part(name, field, to_bin=lambda v: bin_count(int(v))):
        return f"{name}[{to_bin(row[field]) if row[field] else '*'}]"

    return " ".join([part("groups", "groups"), part("tasks", "tasks"),
                     part("cores", "cores", bin_cores), part("gpus", "gpus")])


def write(name, header, rows, out):
    path = os.path.join(out, name)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    print(f"  {name}: {len(rows):,} rows", file=sys.stderr)


def js_divergence(p, q):
    """Jensen-Shannon divergence in bits between two count dicts (0 same, 1 disjoint)."""
    sp, sq = sum(p.values()), sum(q.values())
    if not sp or not sq:
        return None
    total = 0.0
    for key in set(p) | set(q):
        a, b = p.get(key, 0) / sp, q.get(key, 0) / sq
        mid = (a + b) / 2
        if a:
            total += 0.5 * a * math.log2(a / mid)
        if b:
            total += 0.5 * b * math.log2(b / mid)
    return total


def weighted_quantile(pairs, q):
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    if not total:
        return None
    acc = 0.0
    for value, weight in pairs:
        acc += weight
        if acc >= q * total:
            return value
    return pairs[-1][0]


def fmt(x, digits=3):
    if x is None:
        return ""
    return round(x, digits) if isinstance(x, float) else x


# ------------------------------------------------------------- motifs

def motif_tables(rows, kinds, repo_totals, out, top=1000):
    """One row per (motif, kind), plus (motif, "(all)"), in long form."""
    for level in ("topology", "binned", "neutral"):
        workloads, weight, repos = Counter(), Counter(), defaultdict(set)
        for row in rows:
            for kind in (row["kind"], ALL):
                key = (row[level], kind)
                workloads[key] += 1
                weight[key] += row["weight"]
                repos[key].update(row["repos"])
        keep = set()
        for kind in kinds + [ALL]:
            ranked = sorted((m for (m, k) in workloads if k == kind), key=lambda m: -weight[m, kind])
            keep.update(ranked if level == "topology" else ranked[:top])
        table = [[motif, kind, workloads[motif, kind], len(repos[motif, kind]),
                  fmt(100 * weight[motif, kind] / repo_totals[kind], 2)]
                 for (motif, kind) in sorted(workloads, key=lambda mk: (mk[1], -weight[mk]))
                 if motif in keep]
        write(f"motifs_{level}.csv", ["motif", "kind", "workloads", "repos", "repo_share_pct"],
              table, out)


def kind_similarity(rows, kinds, repo_totals, out):
    table = []
    dist = {level: defaultdict(Counter) for level in ("topology", "binned", "neutral", "duration_bin")}
    resourced = defaultdict(Counter)
    for row in rows:
        for level in dist:
            dist[level][row["kind"]][row[level]] += row["weight"]
        if row["neutral"] != NONE:
            resourced[row["kind"]][row["neutral"]] += row["weight"]
    for i, a in enumerate(kinds):
        for b in kinds[i + 1:]:
            shared = set(resourced[a]) & set(resourced[b])
            ta, tb = sum(resourced[a].values()), sum(resourced[b].values())
            cover_a = sum(resourced[a][k] for k in shared) / ta if ta else None
            cover_b = sum(resourced[b][k] for k in shared) / tb if tb else None
            table.append([a, b, repo_totals[a], repo_totals[b],
                          fmt(js_divergence(dist["topology"][a], dist["topology"][b])),
                          fmt(js_divergence(dist["binned"][a], dist["binned"][b])),
                          fmt(js_divergence(dist["neutral"][a], dist["neutral"][b])),
                          fmt(js_divergence(resourced[a], resourced[b])),
                          fmt(js_divergence(dist["duration_bin"][a], dist["duration_bin"][b])),
                          len(shared), fmt(cover_a and 100 * cover_a, 1),
                          fmt(cover_b and 100 * cover_b, 1)])
    write("kind_similarity.csv",
          ["a", "b", "a_repos", "b_repos", "js_topology", "js_binned", "js_neutral",
           "js_neutral_resourced_only", "js_duration", "shared_neutral_motifs",
           "pct_of_a_in_shared", "pct_of_b_in_shared"], table, out)


def kind_distinctive(rows, kinds, repo_totals, out, min_repos=5):
    weight, repos = defaultdict(Counter), defaultdict(set)
    for row in rows:
        weight[row["kind"]][row["neutral"]] += row["weight"]
        repos[row["kind"], row["neutral"]].update(row["repos"])
    table = []
    for k in kinds:
        rest_total = sum(repo_totals[o] for o in kinds if o != k)
        if not rest_total:
            continue
        scored = []
        for motif, w in weight[k].items():
            if len(repos[k, motif]) < min_repos:
                continue
            rest = sum(weight[o][motif] for o in kinds if o != k)
            p, q = (w + 0.5) / (repo_totals[k] + 1), (rest + 0.5) / (rest_total + 1)
            scored.append((math.log2((p / (1 - p)) / (q / (1 - q))), motif, w, rest))
        for score, motif, w, rest in sorted(scored, reverse=True)[:25]:
            table.append([k, motif, len(repos[k, motif]), fmt(100 * w / repo_totals[k], 2),
                          fmt(100 * rest / rest_total, 2), fmt(score, 2)])
    write("kind_distinctive.csv",
          ["kind", "motif", "repos", "repo_share_pct", "other_kinds_share_pct", "log2_odds_ratio"],
          table, out)


def field_summary(rows, kinds, out):
    table = []
    for k in kinds + [ALL]:
        mine = [r for r in rows if k == ALL or r["kind"] == k]
        total = sum(r["weight"] for r in mine)
        for field in ("groups", "tasks", "cores", "gpus", "memory_mib", "duration"):
            pairs = [(r[field], r["weight"]) for r in mine
                     if r[field] is not None and (field != "gpus" or r[field] > 0)]
            given = sum(w for _, w in pairs)
            table.append([k, field, len(pairs), fmt(100 * given / total, 1) if total else "",
                          *(fmt(weighted_quantile(pairs, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9, 0.99))])
    write("fields_by_kind.csv",
          ["kind", "field", "workloads_with_value", "repo_share_pct", "p10", "p25", "p50",
           "p75", "p90", "p99"], table, out)


# ------------------------------------------------------- what workloads run

def token_tables(rows, kinds, out, min_repos=10, min_neighbour_repos=30):
    token_repos = defaultdict(set)
    for row in rows:
        row["tokens"] = [f"image:{t}" for t in row["images"].split()]
        for token in row["tokens"]:
            token_repos[token].update(row["repos"])
    keep = {t for t, r in token_repos.items() if len(r) >= min_repos}

    baseline = Counter()
    profile, workloads = defaultdict(Counter), Counter()
    by_kind = defaultdict(Counter)
    kind_repos = defaultdict(set)
    values = defaultdict(lambda: defaultdict(list))
    gpu_weight, weight_total = Counter(), Counter()
    for row in rows:
        baseline[row["binned"]] += row["weight"]
        for token in row["tokens"]:
            if token not in keep:
                continue
            workloads[token] += 1
            profile[token][row["binned"]] += row["weight"]
            by_kind[token, row["kind"]][row["neutral"]] += row["weight"]
            kind_repos[token, row["kind"]].update(row["repos"])
            weight_total[token] += row["weight"]
            if row["gpus"]:
                gpu_weight[token] += row["weight"]
            for field in ("groups", "tasks", "cores", "memory_mib"):
                if row[field] is not None:
                    values[token][field].append((row[field], row["weight"]))
    base_total = sum(baseline.values())

    def entropy(counter):
        total = sum(counter.values())
        h = -sum(v / total * math.log2(v / total) for v in counter.values() if v)
        return h / math.log2(len(counter)) if len(counter) > 1 else 0.0

    table = []
    for token in sorted(keep, key=lambda t: -len(token_repos[t])):
        prof = profile[token]
        total = sum(prof.values())
        resourced = {k: v for k, v in prof.items() if k != NONE}
        top, top_w = max(resourced.items(), key=lambda kv: kv[1]) if resourced else ("", 0)
        kinds_used = Counter({k: len(kind_repos[token, k]) for k in kinds if kind_repos[token, k]})
        table.append([token, workloads[token], len(token_repos[token]),
                      fmt(100 * prof.get(NONE, 0) / total, 1), top, fmt(100 * top_w / total, 1),
                      fmt(entropy(prof), 3), fmt(js_divergence(prof, baseline), 3),
                      fmt(100 * gpu_weight[token] / weight_total[token], 1),
                      kinds_used.most_common(1)[0][0],
                      *(fmt(weighted_quantile(values[token][f], 0.5)) for f in
                        ("groups", "tasks", "cores", "memory_mib"))])
    write("tokens.csv",
          ["token", "workloads", "repos", "no_resources_pct", "top_motif", "top_motif_pct",
           "motif_entropy", "js_from_all_workloads", "gpu_pct", "top_kind", "median_groups",
           "median_tasks", "median_cores", "median_memory_mib"], table, out)

    # Token and motif pairs that occur together far more than chance.
    pair_repos = defaultdict(set)
    for row in rows:
        if row["binned"] == NONE:
            continue
        for token in row["tokens"]:
            if token in keep:
                pair_repos[token, row["binned"]].update(row["repos"])
    lifts = []
    for (token, motif), repos in pair_repos.items():
        if len(repos) < 5:
            continue
        share = profile[token][motif] / sum(profile[token].values())
        base = baseline[motif] / base_total
        lifts.append([token, motif, len(repos), fmt(100 * share, 1), fmt(100 * base, 2),
                      fmt(share / base, 1)])
    lifts.sort(key=lambda r: -r[5])
    write("token_motif_lift.csv",
          ["token", "motif", "repos", "pct_of_token", "pct_of_all", "lift"], lifts[:2000], out)

    # Tokens whose shape profiles are closest to each other.
    big = [t for t in keep if len(token_repos[t]) >= min_neighbour_repos]
    neighbours = []
    for a in big:
        scored = sorted((js_divergence(profile[a], profile[b]), b) for b in big if b != a)[:5]
        neighbours.append([a, len(token_repos[a])] + [x for d, b in scored for x in (b, fmt(d, 3))])
    neighbours.sort(key=lambda r: -r[1])
    write("token_neighbours.csv",
          ["token", "repos"] + [f"{k}{i}" for i in range(1, 6) for k in ("neighbour", "js")],
          neighbours, out)

    # The same image under different kinds.
    cross = []
    for token in keep:
        present = [k for k in kinds if len(kind_repos[token, k]) >= 5]
        if len(present) < 2:
            continue
        for k in present:
            prof = by_kind[token, k]
            total = sum(prof.values())
            resourced = {m: v for m, v in prof.items() if m != NONE}
            top, top_w = max(resourced.items(), key=lambda kv: kv[1]) if resourced else ("", 0)
            others = [js_divergence(prof, by_kind[token, o]) for o in present if o != k]
            cross.append([token, k, len(kind_repos[token, k]), top, fmt(100 * top_w / total, 1),
                          fmt(statistics.mean(others), 3)])
    cross.sort(key=lambda r: (r[0], kinds.index(r[1])))
    write("token_by_kind.csv",
          ["token", "kind", "repos", "top_motif", "top_motif_pct", "mean_js_to_other_kinds"],
          cross, out)


def summary(rows, kinds, repo_totals, out):
    info = {"shapes": len(rows), "files": len({r["blob_sha"] for r in rows}),
            "repos": len({repo for r in rows for repo in r["repos"]}), "kinds": {}}
    for k in kinds + [ALL]:
        mine = [r for r in rows if k == ALL or r["kind"] == k]
        n = len(mine)
        counts = Counter()
        for r in mine:
            resourced = r["binned"] != NONE
            counts["no_resources"] += not resourced
            for name in r["specified"].split():
                counts["specified_" + name] += 1
            for name in r["assumed"].split():
                counts["assumed_" + name] += resourced
            for name in r["flags"].split():
                counts["flag_" + name] += 1
            counts["names_images"] += bool(r["images"])
            counts["several_roles"] += r["roles"] not in ("0", "1")
        info["kinds"][k] = {
            "workloads": n, "files": len({r["blob_sha"] for r in mine}), "repos": repo_totals[k],
            "controller": mine[0]["controller"] if k != ALL else "",
            "distinct_exact": len({r["exact"] for r in mine}),
            "distinct_binned": len({r["binned"] for r in mine}),
            "distinct_topology": len({r["topology"] for r in mine}),
            "pct": {name: round(100 * v / n, 1) for name, v in sorted(counts.items())},
        }
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(info, handle, indent=1)
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--shapes", default=os.path.join(HERE, "data", "shapes.csv.gz"))
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    rows = load(args.shapes)
    kinds = kinds_of(rows)
    repo_totals = add_weights(rows, kinds)
    print(f"{len(rows):,} shapes in {len(kinds)} kinds", file=sys.stderr)
    summary(rows, kinds, repo_totals, args.out)
    motif_tables(rows, kinds, repo_totals, args.out)
    kind_similarity(rows, kinds, repo_totals, args.out)
    kind_distinctive(rows, kinds, repo_totals, args.out)
    field_summary(rows, kinds, args.out)
    token_tables(rows, kinds, args.out)


if __name__ == "__main__":
    main()
