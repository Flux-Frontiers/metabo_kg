"""A command that reads the graph refuses one that was never built, or holds no nodes."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from metabokg.cli.main import cli
from metabokg.store import MetaStore

COMMANDS = [
    ["query", "--db", "hsa.sqlite", "glucose"],
    ["query", "--db", "hsa.sqlite", "glucose", "--text-only"],
    ["pack", "--db", "hsa.sqlite", "glucose"],
    ["analyze", "--db", "hsa.sqlite"],
    ["analyze-basic", "--db", "hsa.sqlite"],
    ["enrich", "--db", "hsa.sqlite"],
    ["simulate", "--db", "hsa.sqlite", "fba", "--pathway", "x"],
    ["simulate", "--db", "hsa.sqlite", "ode", "--pathway", "x"],
    ["simulate", "--db", "hsa.sqlite", "seed"],
    ["snapshot", "save", "0.1.0", "--db", "hsa.sqlite"],
]


@pytest.mark.parametrize("empty", [False, True], ids=["missing", "empty"])
@pytest.mark.parametrize("args", COMMANDS, ids=" ".join)
def test_a_graph_without_nodes_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], empty: bool
) -> None:
    """An interrupted build leaves a database that holds nothing."""
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "hsa.sqlite"
    if empty:
        MetaStore(db).close()
    before = sorted(p.name for p in tmp_path.iterdir())

    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit)
    assert "Build it first with 'metabokg build'" in result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_info_says_an_empty_graph_is_not_built(tmp_path: Path) -> None:
    MetaStore(tmp_path / "hsa.sqlite").close()
    result = CliRunner().invoke(cli, ["info", "--db", str(tmp_path / "hsa.sqlite")])
    assert result.exit_code == 0 and "[not built" in result.output
