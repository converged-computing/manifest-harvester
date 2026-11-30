"""Turn parsed manifest labels into a workload shape in the form of a Flux jobspec.

A shape is built in three steps, one workload document at a time:

1. blocks(workload)  what each role of the workload asked for: pods, and per pod the CPU,
                     memory and accelerator requests. Nothing is assumed here.
2. resolve(block)    fill the counts a jobspec needs. Every count that had to be assumed
                     is listed in "assumed".
3. jobspec / keys    render the canonical jobspec (RFC 14) and three keys of decreasing
                     detail: exact, binned, topology.

A pod is a group in the jobscript sense: like a PBS select chunk, it is a set of
resources that must land on one node, and it is the slot. A role (a Deployment's pods,
an MPIJob's Launcher or Worker, a RayCluster worker group) is one block.
"""

import json
import math

SHAPE_VERSION = "1"


def _int(value):
    """Integer from a label value, or None for anything that is not a plain number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _positive(value):
    """Number when it is above zero, else None."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


# ---------------------------------------------------------------- blocks

def _tasks_per_pod(workload, role):
    """Processes per pod when the manifest gives them for this role, else None."""
    if workload["group"] == "kubeflow.org" and workload["kind"] == "MPIJob":
        # mpi-operator ranks run on the workers; the launcher runs mpirun.
        if role["role"].lower() == "worker":
            return _int(workload.get("slots_per_worker"))
        return None
    if role.get("procs_per_node") is not None:              # TrainJob numProcPerNode
        return _int(role["procs_per_node"])
    if workload.get("procs_per_node") is not None:          # PyTorchJob nprocPerNode
        return _int(workload["procs_per_node"])
    return None


def _array(role):
    """Completions when a Job runs them in waves (completions above parallelism), else None."""
    completions = _int(role.get("completions"))
    replicas = role.get("replicas")
    if not completions or not replicas:
        return None
    parallelism = replicas // (role.get("job_replicas") or 1)
    return completions if completions > parallelism else None


def blocks(workload):
    """Return ([block], flags): one block per role, as written, with nothing assumed."""
    flags, out = [], []
    for role in workload.get("roles") or []:
        pod = role["pod"]
        replicas = role.get("replicas")
        if replicas is not None and replicas <= 0:
            flags.append("zero_replicas")
            replicas = None
        tpg = _positive(_tasks_per_pod(workload, role))
        out.append({
            "role": role["role"], "groups": replicas,
            "tasks": _positive(_int(role.get("tasks"))),        # MiniCluster tasks
            "tasks_per_group": tpg,
            "cpu_m": _positive(pod.get("cpu_request_m")),
            "gpus": _positive(pod.get("gpus")),
            "memory": _positive(pod.get("memory_request_mib")),
            "cpu_limit": pod.get("cpu_limit_m") is not None,
            "memory_limit": pod.get("memory_limit_mib") is not None,
            "array": _array(role),
        })
    if not out:
        flags.append("no_roles")
    return out, flags


# ---------------------------------------------------------------- resolve

def resolve(block):
    """Fill in the counts a jobspec needs for one role."""
    assumed = []
    groups = block["groups"]
    if groups is None:
        assumed.append("groups")
    n = groups or 1

    tpg, tasks, uneven = block["tasks_per_group"], block["tasks"], False
    if tpg is not None:
        total_tasks = n * tpg
    elif tasks is not None:
        total_tasks = tasks
        tpg = math.ceil(tasks / n)
        uneven = tasks != n * tpg
    else:
        total_tasks = None
        assumed.append("tasks")

    core = None if block["cpu_m"] is None else block["cpu_m"] / 1000
    if core is None:
        assumed.append("cores")
    gpu = int(block["gpus"] or 0)
    memory = block["memory"]
    return {
        "role": block["role"], "groups": groups, "slots": n,
        "tasks": total_tasks, "tasks_per_group": tpg, "uneven_tasks": uneven,
        "cores": None if core is None else core * n,
        "gpus": gpu * n,
        "memory_mib": None if memory is None else memory * n,
        "per_slot": {"core": core, "gpu": gpu,
                     "memory": None if memory is None else max(1, int(round(memory)))},
        "assumed": assumed,
    }


# ----------------------------------------------------------------- render

def jobspec(resolved, workload):
    """Canonical jobspec (RFC 14) for the resolved roles with an empty command; None without roles."""
    if not resolved:
        return None
    resources, tasks = [], []
    for i, r in enumerate(resolved):
        label = "task" if len(resolved) == 1 else f"task{i}"
        per = r["per_slot"]
        # A jobspec counts whole cores; a fractional request is rounded up.
        children = [{"type": "core", "count": max(1, math.ceil(per["core"] or 1))}]
        if per["gpu"]:
            children.append({"type": "gpu", "count": per["gpu"]})
        if per["memory"]:
            children.append({"type": "memory", "count": per["memory"], "unit": "MiB"})
        resources.append({"type": "slot", "count": r["slots"], "label": label, "with": children})
        if r["tasks_per_group"] and not r["uneven_tasks"]:
            count = {"per_slot": r["tasks_per_group"]}
        elif r["tasks"] is not None:
            count = {"total": r["tasks"]}
        else:
            count = {"per_slot": 1}
        tasks.append({"command": [], "slot": label, "count": count})
    system = {}
    duration = workload_duration(workload)
    if duration:
        system["duration"] = duration
    if workload.get("queue"):
        system["queue"] = workload["queue"]
    return {"version": 9999, "resources": resources, "tasks": tasks,
            "attributes": {"system": system}}


def workload_duration(workload):
    """Seconds the workload may run: Job activeDeadlineSeconds or Kubeflow runPolicy, else None."""
    for value in (workload.get("active_deadline_seconds"),
                  (workload.get("run_policy") or {}).get("activeDeadlineSeconds")):
        seconds = _positive(_int(value))
        if seconds:
            return seconds
    return None


# ------------------------------------------------------------------- keys

def bin_count(n):
    """Power-of-two buckets: 1, 2, 3-4, 5-8, ... 513-1024, 1025+."""
    if n <= 2:
        return str(n)
    if n > 1024:
        return "1025+"
    hi = 2 ** math.ceil(math.log2(n))
    return f"{hi // 2 + 1}-{hi}"


def bin_cores(cores):
    """bin_count for a CPU amount that can be fractional; anything under one core is '<1'."""
    if cores < 1:
        return "<1"
    return bin_count(math.ceil(round(cores, 3)))


def bin_memory(mib):
    for gib in (1, 2, 4, 8, 16, 32, 64, 128, 256):
        if mib <= gib * 1024:
            return f"<={gib}G"
    return ">256G"


DURATIONS = [(600, "<=10m"), (3600, "<=1h"), (4 * 3600, "<=4h"), (12 * 3600, "<=12h"),
             (24 * 3600, "<=24h"), (72 * 3600, "<=3d"), (7 * 86400, "<=7d")]


def bin_duration(seconds):
    if not seconds:
        return "unset"
    return next((name for limit, name in DURATIONS if seconds <= limit), ">7d")


def _key(r, level):
    """One role as text, e.g. pod[4]>core[0.5]+gpu[1]+memory[2048]. '*' marks an assumed count."""
    def show(name, value, assumed=False, binned=None):
        if level == "topology":
            return name
        if assumed:
            return f"{name}[*]"
        if level == "exact":
            return f"{name}[{value:g}]" if isinstance(value, float) else f"{name}[{value}]"
        return f"{name}[{binned(value) if binned else bin_count(value)}]"

    per = r["per_slot"]
    leaves = [show("core", per["core"], per["core"] is None, bin_cores)]
    if per["gpu"]:
        leaves.append(show("gpu", per["gpu"]))
    if per["memory"]:
        leaves.append(show("memory", per["memory"], binned=bin_memory))
    return show("pod", r["groups"], "groups" in r["assumed"]) + ">" + "+".join(leaves)


def keys(resolved):
    return {level: " & ".join(_key(r, level) for r in resolved)
            for level in ("exact", "binned", "topology")}


# ----------------------------------------------------------------- shape

NONE = "(no resources requested)"


def shape(workload):
    """Full shape record for one workload document's labels."""
    request, flags = blocks(workload)
    resolved = [resolve(b) for b in request]
    specified = set()
    for b in request:
        for field, name in (("cpu_m", "cores"), ("memory", "memory"), ("gpus", "gpus"),
                            ("tasks", "tasks"), ("tasks_per_group", "tasks_per_group")):
            if b[field] is not None:
                specified.add(name)
        if b["cpu_limit"] or b["memory_limit"]:
            specified.add("limits")
    if any(r["per_slot"]["core"] is not None and r["per_slot"]["core"] % 1 for r in resolved):
        flags.append("fractional_cores")
    if any(r["uneven_tasks"] for r in resolved):
        flags.append("uneven_tasks")
    if len(resolved) > 1:
        flags.append("several_roles")
    groups_known = resolved and all(r["groups"] is not None for r in resolved)
    cores = [r["cores"] for r in resolved if r["cores"] is not None and r["groups"] is not None]
    tasks = [r["tasks"] for r in resolved if r["tasks"] is not None]
    memory = [r["memory_mib"] for r in resolved if r["memory_mib"] is not None and r["groups"] is not None]
    arrays = [b["array"] for b in request if b["array"]]
    duration = workload_duration(workload)
    out = {
        "kind": f"{workload['group'] or 'core'}/{workload['kind']}",
        "specified": sorted(specified),
        "assumed": sorted({a for r in resolved for a in r["assumed"]}),
        "flags": flags, "roles": len(resolved),
        # Neutral totals; None means the manifest did not say.
        "groups": sum(r["groups"] for r in resolved) if groups_known else None,
        "tasks": sum(tasks) if tasks else None,
        "cores": round(sum(cores), 3) if cores else None,
        "gpus": sum(r["gpus"] for r in resolved if r["groups"] is not None),
        "memory_mib": int(round(sum(memory))) if memory else None,
        "duration": duration, "duration_bin": bin_duration(duration),
        "array_count": max(arrays) if arrays else None,
        "jobspec": jobspec(resolved, workload),
    }
    out.update(keys(resolved))
    if not specified & {"cores", "memory", "gpus"}:
        out["binned"] = out["exact"] = out["topology"] = NONE
    return out


def dumps(spec):
    return json.dumps(spec, separators=(",", ":"), sort_keys=True)
