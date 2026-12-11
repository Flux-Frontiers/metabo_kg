# Release Notes -- v0.18.1

> Released: 2026-12-10

A maintenance release. MetaboKG has a new logo, its README images show
wherever the README is rendered, and the locked dependencies clear every open
security alert. The package code does not change.

## What changed

**A new logo.** The cycle: eight compounds on an octagon, with the enzyme at
the center. The README shows it as a banner.

**README images use absolute URLs.** The banner and the architecture diagram
now show when the README is rendered outside GitHub.

**Dependencies are refreshed.** The lock takes filelock 4.5.0, which clears 30
advisories, kgmodule-utils 0.35.0, and sentence-transformers 5.7.0, which
kgmodule-utils now caps below 6.

## Upgrading

Nothing to do. Existing graphs stay valid.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
