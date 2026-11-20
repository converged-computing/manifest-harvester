"""Generate the static corpus site under docs/ from manifests.sqlite.

Writes index.html (overview dashboard + explorer shell, aggregates embedded)
and data/kind-<slug>.json shards with per-workload metadata the explorer loads
lazily. Manifest content is not shipped; the detail view fetches it from
raw.githubusercontent.com at the pinned commit.

    python3 docs/generate.py [--db manifests.sqlite] [--out docs]
"""

import argparse
import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Kinds whose sample is most useful to show on the overview, in display order.
SAMPLE_KINDS = [
    "flux-framework.org/MiniCluster",
    "kubeflow.org/MPIJob",
    "kubeflow.org/PyTorchJob",
    "ray.io/RayJob",
    "argoproj.io/Workflow",
    "batch.volcano.sh/Job",
    "sparkoperator.k8s.io/SparkApplication",
    "jobset.x-k8s.io/JobSet",
    "batch/Job",
]
SAMPLE_MAX_CHARS = 4000


def slug(kind):
    return kind.lower().replace("/", "-").replace(".", "-")


def kind_counts(db):
    return [{"label": m, "value": c, "slug": slug(m)} for m, c in db.execute(
        "SELECT manager, count(*) FROM labels GROUP BY manager ORDER BY 2 DESC")]


def license_counts(db, top=12):
    rows = db.execute(
        "SELECT license, count(*) FROM repos WHERE status='ok' "
        "GROUP BY license ORDER BY 2 DESC").fetchall()
    out, tail = [], 0
    for lic, c in rows:
        if len(out) < top:
            out.append({"label": lic or "none detected", "value": c})
        else:
            tail += c
    if tail:
        out.append({"label": "Other", "value": tail})
    return out


def controller_counts(db):
    counts = {}
    for (totals,) in db.execute("SELECT totals FROM labels"):
        for c in json.loads(totals).get("controllers") or []:
            counts[c] = counts.get(c, 0) + 1
    return [{"label": c, "value": n}
            for c, n in sorted(counts.items(), key=lambda x: -x[1])]


def log2_histogram(values, floor, ceiling, fmt):
    """Bucket positive values into powers of two between floor and ceiling."""
    edges = []
    e = floor
    while e < ceiling:
        edges.append(e)
        e *= 2
    buckets = [0] * (len(edges) + 1)
    dropped = 0
    for v in values:
        if v <= 0:
            dropped += 1
            continue
        for i, edge in enumerate(edges):
            if v <= edge:
                buckets[i] += 1
                break
        else:
            buckets[-1] += 1
    bars = []
    for i, edge in enumerate(edges):
        lo = edges[i - 1] if i else None
        bars.append({"label": f"≤{fmt(edge)}" if lo is None else f"{fmt(lo)}–{fmt(edge)}",
                     "value": buckets[i]})
    bars.append({"label": f">{fmt(edges[-1])}", "value": buckets[-1]})
    return {"bars": bars, "dropped": dropped, "n": len(values)}


def fmt_num(x):
    return f"{x / 1024:g}K" if x >= 1024 else f"{x:g}"


def histograms(db):
    cpu, mem, gpu, pods = [], [], [], []
    for (totals,) in db.execute("SELECT totals FROM labels"):
        t = json.loads(totals)
        for key, acc in (("cpu_cores", cpu), ("memory_gb", mem),
                         ("gpus", gpu), ("pods", pods)):
            if t.get(key) is not None:
                acc.append(t[key])
    return [
        {"title": "CPU cores requested", "unit": "cores",
         **log2_histogram(cpu, 0.25, 512, fmt_num)},
        {"title": "Memory requested", "unit": "GiB",
         **log2_histogram(mem, 0.25, 1024, fmt_num)},
        {"title": "GPUs requested", "unit": "GPUs",
         **log2_histogram(gpu, 1, 512, fmt_num)},
        {"title": "Pods at once", "unit": "pods",
         **log2_histogram(pods, 1, 512, fmt_num)},
    ]


def samples(db):
    out = []
    for kind in SAMPLE_KINDS:
        row = db.execute(
            """
            SELECT l.blob_sha, b.content, l.totals, o.repo, o.commit_sha, o.path,
                   r.license
            FROM labels l
            JOIN blobs b ON b.blob_sha = l.blob_sha
            JOIN occurrences o ON o.blob_sha = l.blob_sha
            LEFT JOIN repos r ON r.repo = o.repo
            WHERE l.manager = ? AND length(b.content) BETWEEN 400 AND ?
              AND r.license IN ('Apache-2.0', 'MIT', 'BSD-3-Clause', 'MIT-0')
            ORDER BY json_extract(l.totals, '$.gpus') DESC,
                     json_extract(l.totals, '$.pods') DESC
            LIMIT 1
            """,
            (kind, SAMPLE_MAX_CHARS),
        ).fetchone()
        if not row:
            continue
        sha, content, totals, repo, commit, path, lic = row
        out.append({"kind": kind, "blob_sha": sha, "repo": repo, "commit": commit,
                    "path": path, "license": lic, "totals": json.loads(totals),
                    "content": content})
    return out


def headline(db):
    one = lambda q: db.execute(q).fetchone()[0]
    return {
        "blobs": one("SELECT count(*) FROM blobs"),
        "repos": one("SELECT count(*) FROM repos WHERE status='ok'"),
        "labels": one("SELECT count(*) FROM labels"),
        "kinds": one("SELECT count(DISTINCT manager) FROM labels"),
        "occurrences": one("SELECT count(*) FROM occurrences"),
        "gpu_blobs": one("SELECT count(DISTINCT blob_sha) FROM labels "
                         "WHERE json_extract(totals, '$.gpus') > 0"),
    }


def shard(db, kind):
    """Columnar per-kind shard: dictionaries + one row per workload label.

    Row: [sha12, repoIdx, path, commit7, licIdx, ctrlIdx, occurrences,
          pods, cpu_cores, memory_gb, gpus]
    The occurrence shown is the blob's first-recorded one; `occurrences` is how
    many repo/path locations the blob appears at in total.
    """
    repos, lics, ctrls = {}, {}, {}
    idx = lambda d, v: d.setdefault(v, len(d))
    rows = []
    for sha, totals, repo, path, commit, occ, lic in db.execute(
            """
            SELECT l.blob_sha, l.totals, o.repo, o.path, o.commit_sha, m.n,
                   r.license
            FROM labels l
            JOIN (SELECT blob_sha, min(rowid) mr, count(*) n FROM occurrences
                  GROUP BY blob_sha) m ON m.blob_sha = l.blob_sha
            JOIN occurrences o ON o.rowid = m.mr
            LEFT JOIN repos r ON r.repo = o.repo
            WHERE l.manager = ?
            """, (kind,)):
        t = json.loads(totals)
        num = lambda v: round(v, 3) if isinstance(v, float) else v
        rows.append([
            sha[:12], idx(repos, repo), path, commit[:7],
            idx(lics, lic or "none"), idx(ctrls, ",".join(t.get("controllers") or [])),
            occ, num(t.get("pods")), num(t.get("cpu_cores")),
            num(t.get("memory_gb")), num(t.get("gpus")),
        ])
    # Interesting rows first: GPUs, then pod count.
    key = lambda r: (-(r[10] or 0), -(r[7] or 0) if isinstance(r[7], (int, float)) else 0)
    rows.sort(key=key)
    back = lambda d: [v for v, _ in sorted(d.items(), key=lambda x: x[1])]
    return {"kind": kind, "repos": back(repos), "licenses": back(lics),
            "controllers": back(ctrls), "rows": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(HERE.parent / "manifests.sqlite"))
    ap.add_argument("--out", default=str(HERE))
    args = ap.parse_args()
    out = Path(args.out)
    (out / "data").mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(args.db)
    kinds = kind_counts(db)
    shards = []
    for k in kinds:
        s = shard(db, k["label"])
        f = f"data/kind-{k['slug']}.json"
        (out / f).write_text(json.dumps(s, separators=(",", ":")))
        shards.append({"kind": k["label"], "slug": k["slug"], "file": f,
                       "rows": len(s["rows"])})
    data = {
        "headline": headline(db),
        "kinds": kinds,
        "licenses": license_counts(db),
        "controllers": controller_counts(db),
        "histograms": histograms(db),
        "samples": samples(db),
        "shards": shards,
    }
    template = (HERE / "template.html").read_text()
    # "</" must not appear inside the inline <script> data block.
    blob = json.dumps(data).replace("</", "<\\/")
    (out / "index.html").write_text(template.replace("/*__DATA__*/null", blob))
    total = sum((out / s["file"]).stat().st_size for s in shards)
    print(f"wrote {out}/index.html and {len(shards)} shards ({total / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
