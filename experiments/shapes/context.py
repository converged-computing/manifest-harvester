"""What a workload runs, read from its labels with fixed rules (no model).

context(workload) returns the container images the workload names, as repository paths
without the registry host, tag or digest, so that "nvcr.io/nvidia/pytorch:24.01-py3" and
"nvcr.io/nvidia/pytorch:23.10-py3" are both "nvidia/pytorch". Images written with
template placeholders are left out. These are evidence, not a classification.
"""

import re

TEMPLATED = re.compile(r"[{}$%<>]")


def image_name(image):
    """Repository path of an image reference, or None for a templated or empty one."""
    if not isinstance(image, str) or not image.strip() or TEMPLATED.search(image):
        return None
    name = image.strip().split("@", 1)[0]
    parts = name.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        parts = parts[1:]
    if parts[-1].count(":"):
        parts[-1] = parts[-1].rsplit(":", 1)[0]
    if len(parts) == 2 and parts[0] == "library":
        parts = parts[1:]
    name = "/".join(parts).lower()
    return name or None


def context(workload):
    """Return the image names of one workload, sorted."""
    names = {image_name(i) for i in workload.get("images") or []}
    return {"images": sorted(n for n in names if n)}
