# Corpus site

A static site over `manifests.sqlite` with three views:

- **Overview** — headline counts, workloads by kind, required controllers,
  repository licenses, resource-request distributions, and one sample manifest
  per kind. Hard labels only; nothing here comes from a model.
- **Explore** — every workload in the corpus (78K+), filterable by kind,
  controller, license, and GPU presence, searchable by repository or path,
  sortable and paginated. Every filter combination is a shareable URL. A row
  expands to detail with a link to the file on GitHub and a button that fetches
  the manifest from `raw.githubusercontent.com` at the pinned commit — the site
  ships only metadata, never manifest text.
- **Shapes** — every workload's resource request written as a Flux jobspec, in the
  same form as the jobscript corpus, and compared across kinds. It reads `data/shapes.json`, which
  `experiments/shapes/site.py` writes (see `experiments/shapes/README.md`).

## Regenerate

```bash
python3 docs/generate.py                 # reads ../manifests.sqlite
python3 docs/generate.py --db other.sqlite --out /tmp/site
```

No dependencies beyond the Python standard library. Outputs `index.html`
(aggregates and samples embedded) and `data/kind-*.json` metadata shards
(~9 MB total) that the Explore view loads lazily per kind.

## Serve

The Explore view fetches the shards, which browsers block from `file:` URLs,
so serve the directory:

```bash
python3 -m http.server --directory docs 8000
```

On GitHub Pages it works as-is. The Overview renders even from `file:`.

`template.html` is the page shell; `generate.py` computes the aggregates and
injects them. Regenerate after any stage that changes the database (`scan`,
`label`).
