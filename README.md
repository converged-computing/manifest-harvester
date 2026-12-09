# harvester: Kubernetes manifests

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25024769.svg)](https://doi.org/10.5281/zenodo.25024769)

Builds a corpus of Kubernetes workload manifests from public GitHub repositories, with a
pinned commit and license for every file: Jobs, Deployments, StatefulSets, MiniClusters,
MPIJobs, PyTorchJobs, JobSets, RayJobs, Argo Workflows, Volcano Jobs, Spark applications
and the rest of the kinds in `detect.py`. It is a copy of jobscript-harvester with the
detector, parser, soft-label task and search plan swapped for manifests; search,
repository metadata, scanning, storage and export are the same code, kept separate so the
two corpora can be built independently.

## Pipeline

```bash
pip install requests selenium pyyaml

# discover repos via web code search in a logged-in browser
python3 harvest.py search
export GITHUB_TOKEN=...

# license, fork, archived, size per repo (REST API)
python3 harvest.py repos

# shallow-clone each repo and detect manifests locally
python3 harvest.py scan --workers 4

# deterministic labels: the scheduling subset
python3 harvest.py label

# or [gemini] / [aws]
pip install "behalf[claude]"
python3 harvest.py soft-label --backend claude --model <model> --limit 100

# compare parsed and model labels
python3 harvest.py agree
python3 harvest.py export --out manifests.jsonl
python3 harvest.py stats
```

**search** opens Chrome with a persistent profile; log in once in that window. The web
search is used because the REST code search runs on the legacy engine, which drops
punctuation from queries and only indexes repositories active in the last year.

**Discovery, not collection.** Search results only identify repositories. `scan` then reads every file under `--max-bytes` (default 384 KB) at the default branch HEAD, so a repository found through one MPIJob contributes all of its manifests, including the plain Jobs and Deployments that are too common to search for.

## Headless, on a cloud instance

The default is the window above: a headed Chrome you log in to by hand. `--headless`
runs without one, for an instance that harvests unattended, and the login then comes
from one of two places:

```bash
# On the machine where the profile is already logged in:
# the profile's github.com cookies, mode 600
python3 harvest.py cookies --out cookies.json      
```

Then scp the cookies.json to the instance.

```bash
# On the instance:
python3 harvest.py search --headless --cookies cookies.json --max-queries 3
rm cookies.json                                     

# the profile keeps the session from here
python3 harvest.py stats
```

or, when there is no logged-in profile to copy from, or the session has expired:

```bash
python3 harvest.py login --headless                 # asks for the password, then each code
```

`login` fills the form and asks at the terminal for whatever GitHub wants next: an
authenticator or SMS code, or the new-device verification code it emails. A passkey
prompt is answered by choosing the authenticator app. A security key or passkey as the
only second factor cannot be used headless; export cookies from a laptop instead. GitHub
sessions last about two weeks.

## License

MIT. See LICENSE, COPYRIGHT and NOTICE.
