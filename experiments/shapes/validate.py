#!/usr/bin/env python3
"""Check every jobspec in data/shapes.csv.gz against the RFC 14 canonical jobspec schema.

    git clone --depth 1 https://github.com/flux-framework/rfc /tmp/rfc
    pip install jsonschema
    python3 experiments/shapes/validate.py --schema /tmp/rfc/data/spec_14/schema.json

Jobspecs are written with an empty command, which the schema rejects, so a placeholder
command is filled in before each check. This checks form only; it does not run Flux.
"""

import argparse
import csv
import gzip
import json
import os
import sys
from collections import Counter

import jsonschema

HERE = os.path.dirname(os.path.abspath(__file__))
csv.field_size_limit(1 << 30)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--schema", required=True, help="spec_14/schema.json from flux-framework/rfc")
    ap.add_argument("--shapes", default=os.path.join(HERE, "data", "shapes.csv.gz"))
    args = ap.parse_args()

    with open(args.schema, encoding="utf-8") as handle:
        validator = jsonschema.Draft7Validator(json.load(handle))
    checked, without, errors = 0, 0, Counter()
    with gzip.open(args.shapes, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row["jobspec"]:
                without += 1
                continue
            spec = json.loads(row["jobspec"])
            for task in spec["tasks"]:
                task["command"] = ["true"]
            checked += 1
            first = next(validator.iter_errors(spec), None)
            if first is not None:
                errors[row["kind"], first.message[:100]] += 1
    print(f"{checked:,} jobspecs checked, {sum(errors.values()):,} invalid, "
          f"{without:,} workloads without roles have none")
    for (kind, message), n in errors.most_common(20):
        print(f"  {n:6,}  {kind}: {message}")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
