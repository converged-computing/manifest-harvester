import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

import analyze  # noqa: E402
import context  # noqa: E402
import extract  # noqa: E402
import parse  # noqa: E402
import shape  # noqa: E402


def shapes_of(kind, text):
    return [shape.shape(w) for w in parse.parse(text, [kind])[kind]["workloads"]]


def shape_of(kind, text):
    (s,) = shapes_of(kind, text)
    return s


DEPLOYMENT = """apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  replicas: 3
  template:
    spec:
      containers:
      - name: app
        image: nginx:1.25
        resources:
          requests: {cpu: 500m, memory: 1Gi}
          limits: {cpu: "1", memory: 2Gi}
"""


def test_deployment_fractional_cores():
    s = shape_of("apps/Deployment", DEPLOYMENT)
    assert s["exact"] == "pod[3]>core[0.5]+memory[1024]"
    assert s["binned"] == "pod[3-4]>core[<1]+memory[<=1G]"
    assert s["topology"] == "pod>core+memory"
    assert (s["groups"], s["tasks"], s["cores"], s["gpus"], s["memory_mib"]) == (3, None, 1.5, 0, 3072)
    assert s["assumed"] == ["tasks"] and "fractional_cores" in s["flags"]
    assert s["specified"] == ["cores", "limits", "memory"]
    slot = s["jobspec"]["resources"][0]
    assert slot["type"] == "slot" and slot["count"] == 3
    assert slot["with"][0] == {"type": "core", "count": 1}
    assert s["jobspec"]["tasks"][0]["count"] == {"per_slot": 1}


def test_limits_only_become_requests():
    s = shape_of("core/Pod", """apiVersion: v1
kind: Pod
metadata: {name: p}
spec:
  containers:
  - name: a
    image: busybox
    resources:
      limits: {cpu: "2", memory: 4Gi, nvidia.com/gpu: 1}
""")
    assert s["exact"] == "pod[1]>core[2]+gpu[1]+memory[4096]"
    assert s["gpus"] == 1 and s["cores"] == 2


def test_no_requests_is_no_resources_but_keeps_pods():
    s = shape_of("apps/StatefulSet", """apiVersion: apps/v1
kind: StatefulSet
metadata: {name: db}
spec:
  replicas: 5
  template:
    spec:
      containers: [{name: db, image: postgres:16}]
""")
    assert s["binned"] == shape.NONE and s["groups"] == 5 and s["cores"] is None


def test_mpijob_tasks_come_from_worker_slots():
    s = shape_of("kubeflow.org/MPIJob", """apiVersion: kubeflow.org/v2beta1
kind: MPIJob
metadata: {name: m}
spec:
  slotsPerWorker: 8
  runPolicy: {activeDeadlineSeconds: 3600}
  mpiReplicaSpecs:
    Launcher:
      replicas: 1
      template:
        spec:
          containers: [{name: l, image: mpioperator/openmpi, resources: {requests: {cpu: 1}}}]
    Worker:
      replicas: 4
      template:
        spec:
          containers:
          - name: w
            image: mpioperator/openmpi
            resources: {limits: {nvidia.com/gpu: 8, cpu: 64, memory: 512Gi}}
""")
    assert s["exact"] == "pod[1]>core[1] & pod[4]>core[64]+gpu[8]+memory[524288]"
    assert (s["groups"], s["tasks"], s["cores"], s["gpus"]) == (5, 32, 257, 32)
    assert s["duration"] == 3600 and s["duration_bin"] == "<=1h"
    assert s["jobspec"]["tasks"][1]["count"] == {"per_slot": 8}
    assert "several_roles" in s["flags"]


def test_minicluster_tasks_spread_over_pods():
    s = shape_of("flux-framework.org/MiniCluster", """apiVersion: flux-framework.org/v1alpha2
kind: MiniCluster
metadata: {name: f}
spec:
  size: 4
  tasks: 16
  containers:
  - image: ghcr.io/converged-computing/metric-lammps:latest
    resources: {limits: {cpu: 4}}
""")
    assert s["exact"] == "pod[4]>core[4]"
    assert s["tasks"] == 16
    assert s["jobspec"]["tasks"][0]["count"] == {"per_slot": 4}


def test_jobset_gang_is_not_an_array_but_a_job_in_waves_is():
    s = shape_of("jobset.x-k8s.io/JobSet", """apiVersion: jobset.x-k8s.io/v1alpha2
kind: JobSet
metadata: {name: js}
spec:
  replicatedJobs:
  - name: workers
    replicas: 2
    template:
      spec:
        parallelism: 4
        completions: 4
        template:
          spec:
            containers: [{name: t, image: x, resources: {limits: {google.com/tpu: 4}}}]
""")
    assert s["exact"] == "pod[8]>core[*]+gpu[4]" and s["array_count"] is None
    s = shape_of("batch/Job", """apiVersion: batch/v1
kind: Job
metadata: {name: j}
spec:
  parallelism: 2
  completions: 10
  activeDeadlineSeconds: 600
  template:
    spec:
      containers: [{name: t, image: x, resources: {requests: {cpu: 2}}}]
""")
    assert s["array_count"] == 10 and s["duration_bin"] == "<=10m"
    assert s["exact"] == "pod[2]>core[2]"


def test_daemonset_pod_count_is_assumed():
    s = shape_of("apps/DaemonSet", """apiVersion: apps/v1
kind: DaemonSet
metadata: {name: d}
spec:
  template:
    spec:
      containers: [{name: d, image: x, resources: {requests: {cpu: 100m, memory: 64Mi}}}]
""")
    assert s["exact"] == "pod[*]>core[0.1]+memory[64]"
    assert "groups" in s["assumed"] and s["groups"] is None and s["cores"] is None


def test_zero_replicas_are_treated_as_not_given():
    s = shape_of("apps/Deployment", DEPLOYMENT.replace("replicas: 3", "replicas: 0"))
    assert s["binned"].startswith("pod[*]>") and "zero_replicas" in s["flags"]


def test_extract_gives_one_row_per_workload():
    text = DEPLOYMENT + "---\n" + DEPLOYMENT.replace("name: web", "name: api")
    labels = parse.parse(text, ["apps/Deployment"])["apps/Deployment"]
    record = {"blob_sha": "abc", "content": text,
              "occurrences": [{"repo": "o/r"}, {"repo": "o/s"}],
              "hard_labels": {"apps/Deployment": {"labels": labels, "totals": parse.totals(labels)}}}
    rows = extract.rows_of(json.dumps(record))
    assert len(rows) == 2
    row = dict(zip(extract.COLUMNS, rows[0]))
    assert row["repos"] == "o/r o/s" and row["images"] == "nginx"
    assert row["attributes"] == "limits"


def test_neutral_key_matches_jobscript_form():
    s = shape_of("apps/Deployment", DEPLOYMENT)
    row = {"binned": s["binned"], "groups": 3.0, "tasks": None, "cores": s["cores"], "gpus": 0.0}
    assert analyze.neutral_key(row) == "groups[3-4] tasks[*] cores[2] gpus[*]"
    row["cores"] = 0.5
    assert analyze.neutral_key(row) == "groups[3-4] tasks[*] cores[<1] gpus[*]"


def test_bins():
    assert [shape.bin_cores(c) for c in (0.1, 0.999, 1, 1.5, 2, 2.0001, 3)] == \
        ["<1", "<1", "1", "2", "2", "2", "3-4"]
    assert shape.bin_memory(1024) == "<=1G" and shape.bin_duration(None) == "unset"


def test_image_names():
    assert context.image_name("nvcr.io/nvidia/pytorch:24.01-py3") == "nvidia/pytorch"
    assert context.image_name("library/nginx:1.25") == "nginx"
    assert context.image_name("localhost:5000/app:dev") == "app"
    assert context.image_name("ghcr.io/a/b@sha256:0123") == "a/b"
    assert context.image_name("{{ .Values.image }}") is None


def test_workload_without_roles_has_no_jobspec():
    s = shape_of("argoproj.io/Workflow", """apiVersion: argoproj.io/v1alpha1
kind: Workflow
metadata: {generateName: w-}
spec:
  entrypoint: main
  workflowTemplateRef: {name: elsewhere}
""")
    assert s["jobspec"] is None and s["binned"] == shape.NONE and "no_roles" in s["flags"]
