# Release Notes -- v0.19.0

> Released: 2026-12-29

MetaboKG is now a plugin for Claude Code and Codex, and `metabokg snapshot
save` reports correctly when nothing has changed.

## What changed

**The `metabokg` plugin.** Install it from the `flux-frontiers` marketplace. It
starts the MCP server for the open project and carries both MetaboKG skills,
so no `.mcp.json` entry is needed.

**Unchanged snapshots.** With kgmodule-utils 0.41 or later, nothing is saved
when the graph matches the last snapshot. The command used to print `None` as
the saved path and now says that nothing changed.

**Installing from PyPI.** The package has been on PyPI since 0.18.1 as
`metabo-kg`. The docs now use that name; some said `metabokg`.

**A security update.** The lock carries pyarrow 26.0.1, which fixes a critical
flaw in the Brotli decoder it includes. Only the optional Streamlit app uses
pyarrow.

## Upgrading

Upgrade with `uv tool upgrade metabo-kg` or `pip install -U metabo-kg`. The
package now requires kgmodule-utils 0.40.0 or later. If you installed the
Streamlit app's extra, run `pip install -U pyarrow` too. Existing graphs stay
valid.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
