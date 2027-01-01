# Release Notes -- v0.20.0

> Released: 2027-01-01

MetaboKG now finds saved snapshots, refuses a graph that was never built, and
opens the same default graph from Python as from the command line.

## What changed

**Snapshots are found.** `metabokg snapshot save` writes beside the graph, but
`list`, `show`, `diff`, `prune` and the MCP snapshot tools looked in the current
folder and reported none. They now read beside the graph, and the MCP tools
follow `--repo`. `snapshot prune` therefore has snapshots to remove: run it with
`--dry-run` first.

**An empty graph is refused.** An interrupted build leaves a graph with no nodes.
Commands that read a graph now stop, say how to build it and exit with status 1,
as they do when the file is missing. `metabokg init` builds it instead of
skipping it.

**New Python defaults.** `MetaKG()` opens `METABOKG_DB`, or else
`data/hsa_pathways/.metabokg/hsa.sqlite`, as the commands do. Vectors default to
`vectors.sqlite` beside the graph.

## Upgrading

Upgrade with `uv tool upgrade metabo-kg` or `pip install -U metabo-kg`. If your
code calls `MetaKG()` to open `.metabokg/hsa.sqlite` in the current folder, pass
that path as `db_path`. Existing graphs stay valid.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
