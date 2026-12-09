#!/usr/bin/env python3
"""Write one shape per workload document from the corpus export.

    python3 harvest.py export --out manifests.jsonl     # once, from the repository root
    python3 experiments/shapes/extract.py               # writes data/shapes.csv.gz

The output has one row per workload document (a file with three Deployments gives three
rows) with the neutral totals, the three shape keys, the jobspec as JSON, the attributes
the workload sets, and the images it runs (see context.py).
"""

import argparse
import csv
import gzip
import json
import multiprocessing
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import context  # noqa: E402
import shape  # noqa: E402

COLUMNS = ["blob_sha", "workload", "kind", "controller", "repos", "roles", "specified", "assumed",
           "flags", "groups", "tasks", "cores", "gpus", "memory_mib", "duration", "duration_bin",
           "array_count", "topology", "binned", "exact",
           "attributes", "namespace", "queue", "priority_class", "scheduler_name", "runtime_class",
           "node_selector", "tolerations", "accelerators", "volumes", "image_access",
           "images", "jobspec"]

# Settings that are not resources; "attributes" lists the ones a workload sets.
ATTRIBUTES = ["namespace", "queue", "priority_class", "scheduler_name", "runtime_class",
              "node_selector", "affinity", "topology_spread", "tolerations", "host_network",
              "deadline", "backoff_limit", "schedule", "limits", "volumes", "private_images"]


def text(value):
    """One short line for a label value."""
    return " ".join(str(value).split())[:60] if value not in (None, "") else ""


def words(values):
    """Space-separated, sorted, deduplicated short tokens (spaces inside a token become '_')."""
    return " ".join(sorted({text(v).replace(" ", "_") for v in values if text(v)}))


def attributes(workload, s):
    """Attribute columns for one workload."""
    pods = [r["pod"] for r in workload.get("roles") or []]
    selector = {f"{k}={v}" for p in pods for k, v in (p.get("node_selector") or {}).items()}
    # text(): an unrendered template can leave a mapping where the key should be.
    tolerations = {text(t.get("key")) or f"({text(t.get('operator')) or 'any'})"
                   for p in pods for t in p.get("tolerations") or [] if isinstance(t, dict)}
    volumes = {v for p in pods for v in (p.get("volumes") or {})}
    access = set((workload.get("image_access") or {}).values())
    present = {
        "namespace": workload.get("namespace"), "queue": workload.get("queue"),
        "priority_class": any(p.get("priority_class") for p in pods),
        "scheduler_name": any(p.get("scheduler_name") for p in pods),
        "runtime_class": any(p.get("runtime_class") for p in pods),
        "node_selector": selector, "affinity": any(p.get("affinity") for p in pods),
        "topology_spread": any(p.get("topology_spread") for p in pods),
        "tolerations": tolerations, "host_network": any(p.get("host_network") for p in pods),
        "deadline": s["duration"], "backoff_limit": workload.get("backoff_limit") is not None,
        "schedule": workload.get("schedule"), "limits": "limits" in s["specified"],
        "volumes": volumes - {"empty_dir"}, "private_images": access & {"private", "templated"},
    }
    return {
        "attributes": " ".join(a for a in ATTRIBUTES if present[a]),
        "namespace": text(workload.get("namespace")), "queue": text(workload.get("queue")),
        "priority_class": words(p.get("priority_class") for p in pods),
        "scheduler_name": words(p.get("scheduler_name") for p in pods),
        "runtime_class": words(p.get("runtime_class") for p in pods),
        "node_selector": words(selector), "tolerations": words(tolerations),
        "accelerators": words(workload.get("accelerators") or {}),
        "volumes": words(volumes), "image_access": words(access),
    }


def rows_of(line):
    """Shape rows for one exported record."""
    record = json.loads(line)
    repos = " ".join(sorted({o["repo"] for o in record["occurrences"]}))
    rows = []
    for kind, entry in sorted(record["hard_labels"].items()):
        for i, workload in enumerate(entry["labels"].get("workloads") or []):
            s = shape.shape(workload)
            row = {"blob_sha": record["blob_sha"], "workload": i, "kind": kind,
                   "controller": workload.get("controller") or "", "repos": repos,
                   "roles": s["roles"], "specified": " ".join(s["specified"]),
                   "assumed": " ".join(s["assumed"]), "flags": " ".join(s["flags"]),
                   "images": " ".join(context.context(workload)["images"]),
                   "jobspec": "" if s["jobspec"] is None else shape.dumps(s["jobspec"])}
            row.update(attributes(workload, s))
            for field in ("groups", "tasks", "cores", "gpus", "memory_mib", "duration",
                          "duration_bin", "array_count", "topology", "binned", "exact"):
                row[field] = "" if s[field] is None else s[field]
            rows.append([row[c] for c in COLUMNS])
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", default=os.path.join(HERE, "..", "..", "manifests.jsonl"))
    ap.add_argument("--out", default=os.path.join(HERE, "data", "shapes.csv.gz"))
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    args = ap.parse_args()

    if not os.path.exists(args.export):
        sys.exit(f"no export at {args.export}; run harvest.py export --out manifests.jsonl first")
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    total = 0
    with open(args.export, encoding="utf-8") as source, \
            gzip.open(args.out, "wt", encoding="utf-8", newline="") as handle, \
            multiprocessing.Pool(args.workers) as pool:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for n, rows in enumerate(pool.imap(rows_of, source, chunksize=64), 1):
            writer.writerows(rows)
            total += len(rows)
            if n % 1000 == 0:
                print(f"\r{n:,} files, {total:,} shapes", end="", file=sys.stderr)
    print(f"\nwrote {total:,} shapes to {os.path.relpath(args.out)}", file=sys.stderr)


if __name__ == "__main__":
    main()
