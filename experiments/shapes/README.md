# Workload shapes

Every workload in the corpus is turned into a shape, written as a Flux jobspec, so that
Kubernetes requests can be counted, compared across kinds, and compared with the batch
jobscripts in [jobscript-harvester](https://github.com/converged-computing/jobscript-harvester),
which writes its shapes the same way.

```bash
python3 harvest.py export --out manifests.jsonl     # once, from the repository root
python3 experiments/shapes/extract.py               # data/shapes.csv.gz, one row per workload
python3 experiments/shapes/analyze.py               # results/*.csv
python3 experiments/shapes/counts.py                # results/: resource histograms and attribute counts
python3 experiments/shapes/site.py                  # docs/data/shapes.json, for the Shapes tab of docs/index.html
python3 -m pytest experiments/shapes
```

## What a shape is

`shape.py` reads the parsed labels of one workload document and builds a jobspec resource
tree. Each role of the workload (a Deployment's pods, an MPIJob's Launcher and Worker, a
RayCluster's head and worker groups) is one part of the shape: its pod count, then what one
pod requests.

```
pod[1]>core[1] & pod[4]>core[64]+gpu[8]+memory[524288]      duration 3600
```

A pod is a set of resources that has to fit on one node, like a PBS select chunk, so it is
both the group and the slot. Requests are what the scheduler reads: requests, or limits
when a container gives only limits. GPUs means any accelerator in the parser's list
(`nvidia.com/gpu`, `google.com/tpu`, `habana.ai/gaudi`, ...). Anything the manifest did not
say is never filled in silently: counts that had to be assumed to make a valid jobspec are
listed in the `assumed` column and shown as `*` in the keys.

Each shape has four keys, from most to least detail:

| Key | Example |
|---|---|
| `exact` | `pod[1]>core[1] & pod[4]>core[64]+gpu[8]` |
| `binned` | `pod[1]>core[1] & pod[3-4]>core[33-64]+gpu[5-8]` (counts in powers of two) |
| `neutral` | `groups[5-8] tasks[17-32] cores[257-512] gpus[17-32]` (totals only) |
| `topology` | `pod>core & pod>core+gpu` |

`neutral` has the same form as in jobscript-harvester, so motifs from the two corpora can
be matched directly. It adds `cores[<1]` for requests under one core, which batch scripts
cannot make. A workload with no CPU, memory or accelerator request (the BestEffort class)
is `(no resources requested)`.

Tasks are known only where the manifest gives them: MPIJob `slotsPerWorker` (for the
workers; the launcher runs `mpirun`), PyTorchJob `nprocPerNode`, TrainJob `numProcPerNode`
and MiniCluster `tasks`. Run time comes from Job `activeDeadlineSeconds` and Kubeflow
`runPolicy.activeDeadlineSeconds`. A Job whose completions exceed its parallelism runs in
waves, like a job array, and its completions are the `array_count`.

`context.py` reads the images each workload names, without registry host, tag or digest,
so every version of `nvidia/pytorch` counts together. No model is involved.

## Results

| File | Contents |
|---|---|
| `summary.json` | per kind: how many shapes, what was specified, what was assumed |
| `motifs_*.csv` | motif counts per kind, at each key level, in long form (kind `(all)` is every kind) |
| `fields_by_kind.csv` | quantiles of pods, tasks, cores, GPUs, memory and run time |
| `kind_similarity.csv` | how far apart two kinds' motif distributions are |
| `kind_distinctive.csv` | motifs that one kind has far more of than the rest |
| `resource_counts.csv` | histograms of each resource |
| `attributes.csv`, `attribute_values.csv` | scheduling settings besides resources, and their values |
| `tokens.csv` | for each image: its usual shape and how specific it is |
| `token_neighbours.csv` | images with the most similar shape profiles |
| `token_by_kind.csv` | the same image under different kinds |
| `token_motif_lift.csv` | image and motif pairs that occur together more than chance |

Counts come as workloads and as repository weight. Repository weight gives each repository
one vote per kind, split over its workloads of that kind, and counts a file copied
verbatim into many repositories once. Distances are Jensen-Shannon divergence in bits: 0
is identical, 1 is no overlap.

## Checking the jobspecs

```bash
git clone --depth 1 https://github.com/flux-framework/rfc /tmp/rfc
pip install jsonschema
python3 experiments/shapes/validate.py --schema /tmp/rfc/data/spec_14/schema.json
```

This checks every jobspec against the RFC 14 schema, with a placeholder command since the
jobspecs are written without one. Workloads with no roles (an Argo Workflow that only
references a WorkflowTemplate, for example) have no jobspec.

## Limits

- The jobspecs match the RFC 14 schema but have not been run through Flux.
- One row is one workload document, not one file: a file with three Deployments gives
  three shapes.
- Replica counts come from the parser, which uses the API default of 1 when a manifest
  leaves the field out, so a missing replica count is not marked as assumed. DaemonSet and
  Argo template pod counts are unknown and are.
- A jobspec counts whole cores, so a request of `250m` becomes one core in the jobspec. The
  keys and the `cores` column keep the fraction.
- Init containers are not counted in a pod's requests.
- Helm templates are not rendered, so charts are missing.
