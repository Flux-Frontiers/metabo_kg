"""
Tests for metabokg.orchestrator — MetaKG top-level orchestrator and result types.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from kg_utils.stats import stats_problems

from metabokg import MetabolicRuntimeStats, MetaKG
from metabokg.cli.options import resolve_db, resolve_vectors
from metabokg.embed import SeedHit
from metabokg.primitives import (
    KIND_COMPOUND,
    KIND_ENZYME,
    KIND_PATHWAY,
    KIND_REACTION,
    MetaEdge,
    MetaNode,
    node_id,
)


@pytest.fixture()
def kg_with_data(tmp_path):
    """Create a MetaKG instance with some test data."""
    kg = MetaKG(
        db_path=tmp_path / "test.sqlite",
        vectors_path=tmp_path / "vectors.sqlite",
    )

    # Write test data
    nodes = [
        MetaNode(
            id=node_id(KIND_COMPOUND, "kegg", "C00031"),
            kind=KIND_COMPOUND,
            name="D-Glucose",
            formula="C6H12O6",
            xrefs='{"kegg": "C00031"}',
            source_format="csv",
        ),
        MetaNode(
            id=node_id(KIND_COMPOUND, "kegg", "C00022"),
            kind=KIND_COMPOUND,
            name="Pyruvate",
            formula="C3H4O3",
            xrefs='{"kegg": "C00022"}',
            source_format="csv",
        ),
        MetaNode(
            id=node_id(KIND_REACTION, "kegg", "R00200"),
            kind=KIND_REACTION,
            name="Pyruvate dehydrogenase",
            stoichiometry=json.dumps(
                {
                    "substrates": [{"id": node_id(KIND_COMPOUND, "kegg", "C00022"), "stoich": 1.0}],
                    "products": [{"id": node_id(KIND_COMPOUND, "kegg", "C00031"), "stoich": 1.0}],
                }
            ),
            xrefs='{"kegg": "R00200"}',
            source_format="csv",
        ),
        MetaNode(
            id=node_id(KIND_PATHWAY, "kegg", "hsa00010"),
            kind=KIND_PATHWAY,
            name="Glycolysis",
            source_format="csv",
        ),
        MetaNode(
            id=node_id(KIND_ENZYME, "ec", "2.7.1.1"),
            kind=KIND_ENZYME,
            name="Hexokinase",
            ec_number="2.7.1.1",
            xrefs='{"ec": "2.7.1.1"}',
            source_format="csv",
        ),
    ]

    edges = [
        MetaEdge(
            src=node_id(KIND_COMPOUND, "kegg", "C00022"),
            rel="SUBSTRATE_OF",
            dst=node_id(KIND_REACTION, "kegg", "R00200"),
            evidence='{"stoich": 1.0}',
        ),
        MetaEdge(
            src=node_id(KIND_REACTION, "kegg", "R00200"),
            rel="PRODUCT_OF",
            dst=node_id(KIND_COMPOUND, "kegg", "C00031"),
            evidence='{"stoich": 1.0}',
        ),
        MetaEdge(
            src=node_id(KIND_ENZYME, "ec", "2.7.1.1"),
            rel="CATALYZES",
            dst=node_id(KIND_REACTION, "kegg", "R00200"),
        ),
        MetaEdge(
            src=node_id(KIND_PATHWAY, "kegg", "hsa00010"),
            rel="CONTAINS",
            dst=node_id(KIND_REACTION, "kegg", "R00200"),
        ),
    ]

    kg.store.write(nodes, edges)
    yield kg
    kg.close()


@pytest.fixture()
def empty_kg(tmp_path):
    """Create an empty MetaKG instance."""
    kg = MetaKG(
        db_path=tmp_path / "empty.sqlite",
        vectors_path=tmp_path / "empty_vectors.sqlite",
    )
    yield kg
    kg.close()


class TestMetabolicRuntimeStats:
    """Tests for MetabolicRuntimeStats dataclass."""

    def test_basic_construction(self):
        """Test basic instantiation with required fields."""
        stats = MetabolicRuntimeStats(
            total_nodes=10,
            total_edges=15,
            node_counts={"compound": 5, "reaction": 3, "enzyme": 2},
            edge_counts={"SUBSTRATE_OF": 8, "CATALYZES": 7},
        )
        assert stats.total_nodes == 10
        assert stats.total_edges == 15
        assert stats.node_counts["compound"] == 5
        assert stats.edge_counts["SUBSTRATE_OF"] == 8

    def test_with_index_stats(self):
        """Test instantiation with index stats."""
        stats = MetabolicRuntimeStats(
            total_nodes=100,
            total_edges=200,
            node_counts={"compound": 50},
            edge_counts={"SUBSTRATE_OF": 200},
            indexed_rows=50,
            index_dim=384,
        )
        assert stats.indexed_rows == 50
        assert stats.index_dim == 384

    def test_index_stats_optional(self):
        """Test that index stats are optional (None by default)."""
        stats = MetabolicRuntimeStats(
            total_nodes=10,
            total_edges=15,
            node_counts={"compound": 5},
            edge_counts={"SUBSTRATE_OF": 8},
        )
        assert stats.indexed_rows is None
        assert stats.index_dim is None

    def test_to_dict(self):
        """Test serialization to dictionary."""
        stats = MetabolicRuntimeStats(
            total_nodes=10,
            total_edges=15,
            node_counts={"compound": 5},
            edge_counts={"SUBSTRATE_OF": 8},
            indexed_rows=5,
            index_dim=384,
        )
        d = stats.to_dict()
        assert d["total_nodes"] == 10
        assert d["total_edges"] == 15
        assert d["node_counts"] == {"compound": 5}
        assert d["edge_counts"] == {"SUBSTRATE_OF": 8}
        assert d["indexed_rows"] == 5
        assert d["index_dim"] == 384

    def test_str_without_index(self):
        """Test string representation without index stats."""
        stats = MetabolicRuntimeStats(
            total_nodes=10,
            total_edges=15,
            node_counts={"compound": 5, "reaction": 3},
            edge_counts={"SUBSTRATE_OF": 8, "CATALYZES": 7},
        )
        s = str(stats)
        assert "nodes" in s
        assert "edges" in s
        assert "10" in s
        assert "15" in s
        assert "indexed" not in s

    def test_str_with_index(self):
        """Test string representation with index stats."""
        stats = MetabolicRuntimeStats(
            total_nodes=10,
            total_edges=15,
            node_counts={"compound": 5},
            edge_counts={"SUBSTRATE_OF": 8},
            indexed_rows=5,
            index_dim=384,
        )
        s = str(stats)
        assert "indexed" in s
        assert "384" in s


class TestMetaKGGetStats:
    """Tests for MetaKG.get_stats() method."""

    def test_get_stats_returns_runtime_stats(self, kg_with_data):
        """Test that get_stats returns MetabolicRuntimeStats."""
        stats = kg_with_data.get_stats()
        assert isinstance(stats, MetabolicRuntimeStats)

    def test_get_stats_correct_node_counts(self, kg_with_data):
        """Test that node counts are correct."""
        stats = kg_with_data.get_stats()
        assert stats.total_nodes == 5
        assert stats.node_counts["compound"] == 2
        assert stats.node_counts["reaction"] == 1
        assert stats.node_counts["enzyme"] == 1
        assert stats.node_counts["pathway"] == 1

    def test_get_stats_correct_edge_counts(self, kg_with_data):
        """Test that edge counts are correct."""
        stats = kg_with_data.get_stats()
        assert stats.total_edges == 4
        assert stats.edge_counts["SUBSTRATE_OF"] == 1
        assert stats.edge_counts["PRODUCT_OF"] == 1
        assert stats.edge_counts["CATALYZES"] == 1
        assert stats.edge_counts["CONTAINS"] == 1

    def test_get_stats_empty_database(self, empty_kg):
        """Test get_stats on empty database."""
        stats = empty_kg.get_stats()
        assert stats.total_nodes == 0
        assert stats.total_edges == 0
        assert len(stats.node_counts) == 0
        assert len(stats.edge_counts) == 0

    def test_get_stats_multiple_calls_consistent(self, kg_with_data):
        """Test that multiple calls to get_stats return consistent results."""
        stats1 = kg_with_data.get_stats()
        stats2 = kg_with_data.get_stats()
        assert stats1.total_nodes == stats2.total_nodes
        assert stats1.total_edges == stats2.total_edges
        assert stats1.node_counts == stats2.node_counts
        assert stats1.edge_counts == stats2.edge_counts

    def test_get_stats_no_internal_exposure(self, kg_with_data):
        """Test that get_stats provides API without internal `.store` access."""
        # This test ensures users don't need to access kg.store
        stats = kg_with_data.get_stats()
        # User can access everything they need from stats object
        assert hasattr(stats, "total_nodes")
        assert hasattr(stats, "total_edges")
        assert hasattr(stats, "node_counts")
        assert hasattr(stats, "edge_counts")
        assert hasattr(stats, "indexed_rows")
        assert hasattr(stats, "index_dim")

    def test_get_stats_printable(self, kg_with_data):
        """Test that stats can be printed nicely."""
        stats = kg_with_data.get_stats()
        output = str(stats)
        assert len(output) > 0
        assert "nodes" in output.lower()
        assert "edges" in output.lower()

    def test_get_stats_serializable(self, kg_with_data):
        """Test that stats can be serialized to dict."""
        stats = kg_with_data.get_stats()
        d = stats.to_dict()
        assert isinstance(d, dict)
        assert "total_nodes" in d
        assert "total_edges" in d
        assert "node_counts" in d
        assert "edge_counts" in d


class TestMetaKGStats:
    """Tests for MetaKG.stats() -- the fleet stats shape."""

    def test_returns_the_fleet_shape(self, kg_with_data):
        s = kg_with_data.stats()
        assert stats_problems(s) == []
        assert s["kind"] == "metabolic"

    def test_domain_keys_present(self, kg_with_data):
        s = kg_with_data.stats()
        assert "pathway_count" in s
        assert "compound_count" in s
        assert "reaction_count" in s

    def test_domain_counts_correct(self, kg_with_data):
        s = kg_with_data.stats()
        assert s["pathway_count"] == 1
        assert s["compound_count"] == 2
        assert s["reaction_count"] == 1

    def test_node_and_edge_counts_correct(self, kg_with_data):
        s = kg_with_data.stats()
        assert s["nodes"]["total"] == 5
        assert s["edges"]["total"] == 4
        assert s["nodes"]["by_kind"]["compound"] == 2

    def test_empty_kg_returns_zeros(self, empty_kg):
        s = empty_kg.stats()
        assert stats_problems(s) == []
        assert s["nodes"]["total"] == 0
        assert s["edges"]["total"] == 0
        assert s["pathway_count"] == 0
        assert s["compound_count"] == 0
        assert s["reaction_count"] == 0

    def test_never_raises(self, empty_kg):
        s = empty_kg.stats()
        assert isinstance(s, dict)

    def test_consistent_with_get_stats(self, kg_with_data):
        s = kg_with_data.stats()
        runtime = kg_with_data.get_stats()
        assert s["nodes"]["total"] == runtime.total_nodes
        assert s["edges"]["total"] == runtime.total_edges
        assert s["nodes"]["by_kind"] == runtime.node_counts
        assert s["edges"]["by_rel"] == runtime.edge_counts
        assert s["pathway_count"] == runtime.node_counts.get("pathway", 0)


# ---------------------------------------------------------------------------
# Helpers for query tests — inject a mock index so no model load is needed
# ---------------------------------------------------------------------------


def _mock_index(hits: list[SeedHit]) -> MagicMock:
    idx = MagicMock()
    idx.search.return_value = hits
    return idx


def _seed(node_id_val: str, kind: str, name: str, distance: float = 0.1) -> SeedHit:
    return SeedHit(id=node_id_val, kind=kind, name=name, distance=distance, rank=0)


class TestMetaKGQuery:
    """Tests for MetaKG.query(text, k, hop)."""

    def test_query_returns_seed_hits(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        pyruvate_id = node_id(KIND_COMPOUND, "kegg", "C00022")
        kg_with_data._index = _mock_index(
            [
                _seed(glucose_id, KIND_COMPOUND, "D-Glucose"),
                _seed(pyruvate_id, KIND_COMPOUND, "Pyruvate", distance=0.2),
            ]
        )
        result = kg_with_data.query("glucose", k=2)
        assert len(result.hits) == 2
        ids = {h["id"] for h in result.hits}
        assert glucose_id in ids
        assert pyruvate_id in ids

    def test_query_attaches_distance(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        kg_with_data._index = _mock_index(
            [_seed(glucose_id, KIND_COMPOUND, "D-Glucose", distance=0.42)]
        )
        result = kg_with_data.query("glucose", k=1)
        assert result.hits[0]["_distance"] == pytest.approx(0.42)

    def test_query_skips_missing_nodes(self, kg_with_data):
        kg_with_data._index = _mock_index([_seed("cpd:kegg:MISSING", KIND_COMPOUND, "Ghost")])
        result = kg_with_data.query("ghost", k=1)
        assert result.hits == []

    def test_query_hop0_returns_seeds_only(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        kg_with_data._index = _mock_index([_seed(glucose_id, KIND_COMPOUND, "D-Glucose")])
        result = kg_with_data.query("glucose", k=1, hop=0)
        assert len(result.hits) == 1
        assert result.hits[0]["id"] == glucose_id

    def test_query_hop1_expands_to_reaction(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        rxn_id = node_id(KIND_REACTION, "kegg", "R00200")
        kg_with_data._index = _mock_index([_seed(glucose_id, KIND_COMPOUND, "D-Glucose")])
        result = kg_with_data.query("glucose", k=1, hop=1)
        ids = {h["id"] for h in result.hits}
        assert glucose_id in ids
        assert rxn_id in ids

    def test_query_hop2_expands_further(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        pyruvate_id = node_id(KIND_COMPOUND, "kegg", "C00022")
        kg_with_data._index = _mock_index([_seed(glucose_id, KIND_COMPOUND, "D-Glucose")])
        result = kg_with_data.query("glucose", k=1, hop=2)
        ids = {h["id"] for h in result.hits}
        assert pyruvate_id in ids

    def test_query_result_query_field(self, kg_with_data):
        kg_with_data._index = _mock_index([])
        result = kg_with_data.query("my query text", k=5)
        assert result.query == "my query text"


class TestMetaKGQueryPathway:
    """Tests for MetaKG.query_pathway(name, k, hop)."""

    def test_query_pathway_returns_only_pathways(self, kg_with_data):
        glucose_id = node_id(KIND_COMPOUND, "kegg", "C00031")
        pwy_id = node_id(KIND_PATHWAY, "kegg", "hsa00010")
        # Index returns both; only the pathway node should survive the kind filter
        kg_with_data._index = _mock_index(
            [
                _seed(glucose_id, KIND_COMPOUND, "D-Glucose"),
                _seed(pwy_id, KIND_PATHWAY, "Glycolysis"),
            ]
        )
        result = kg_with_data.query_pathway("glycolysis", k=2)
        assert all(h["kind"] == KIND_PATHWAY for h in result.hits)
        assert len(result.hits) == 1

    def test_query_pathway_includes_member_count(self, kg_with_data):
        pwy_id = node_id(KIND_PATHWAY, "kegg", "hsa00010")
        kg_with_data._index = _mock_index([_seed(pwy_id, KIND_PATHWAY, "Glycolysis")])
        result = kg_with_data.query_pathway("glycolysis", k=1)
        assert "member_count" in result.hits[0]
        assert result.hits[0]["member_count"] == 1  # one CONTAINS edge in fixture

    def test_query_pathway_hop1_expands(self, kg_with_data):
        pwy_id = node_id(KIND_PATHWAY, "kegg", "hsa00010")
        rxn_id = node_id(KIND_REACTION, "kegg", "R00200")
        kg_with_data._index = _mock_index([_seed(pwy_id, KIND_PATHWAY, "Glycolysis")])
        result = kg_with_data.query_pathway("glycolysis", k=1, hop=1)
        ids = {h["id"] for h in result.hits}
        assert rxn_id in ids

    def test_query_pathway_no_results(self, kg_with_data):
        kg_with_data._index = _mock_index([])
        result = kg_with_data.query_pathway("nonexistent pathway", k=5)
        assert result.hits == []


# ---------------------------------------------------------------------------
# Vector-store seam (0.10.0: lancedb_dir -> vectors_path)
# ---------------------------------------------------------------------------


class TestVectorsPath:
    """MetaKG's public vector-store surface after the sqlite-vec migration."""

    def test_default_is_a_sqlite_file_beside_the_graph(self, tmp_path, monkeypatch):
        """Not in the current folder, which can hold another corpus."""
        monkeypatch.chdir(tmp_path)
        kg = MetaKG(db_path=tmp_path / "elsewhere" / "cge.sqlite")
        assert kg.vectors_path == tmp_path / "elsewhere" / "vectors.sqlite"

    def test_no_arguments_open_the_graph_the_commands_open(self, monkeypatch):
        monkeypatch.delenv("METABOKG_DB", raising=False)
        monkeypatch.delenv("METABOKG_VECTORS", raising=False)
        kg = MetaKG()
        assert kg.db_path == Path(resolve_db(None))
        assert kg.vectors_path == Path(resolve_vectors(None))

    def test_explicit_path_is_honoured(self, tmp_path):
        kg = MetaKG(db_path=tmp_path / "g.sqlite", vectors_path=tmp_path / "v.sqlite")
        assert kg.vectors_path == tmp_path / "v.sqlite"

    def test_string_paths_are_coerced(self, tmp_path):
        kg = MetaKG(db_path=str(tmp_path / "g.sqlite"), vectors_path=str(tmp_path / "v.sqlite"))
        assert kg.vectors_path == tmp_path / "v.sqlite"

    def test_removed_parameters_are_rejected(self, tmp_path):
        """`lancedb_dir` and `table` are gone — passing them must fail loudly."""
        with pytest.raises(TypeError):
            MetaKG(db_path=tmp_path / "g.sqlite", lancedb_dir=tmp_path / "lancedb")
        with pytest.raises(TypeError):
            MetaKG(db_path=tmp_path / "g.sqlite", table="metabokg_nodes")

    def test_repr_names_the_vector_store(self, kg_with_data):
        text = repr(kg_with_data)
        assert "vectors_path" in text
        assert "lancedb" not in text.lower()

    def test_index_property_builds_against_vectors_path(self, tmp_path, monkeypatch):
        """The lazy `index` property is the only construction site for MetaIndex."""
        captured = {}

        class _StubEmbedder:
            dim = 8

        monkeypatch.setattr(
            "metabokg.embed.SentenceTransformerEmbedder", lambda _m: _StubEmbedder()
        )
        monkeypatch.setattr(
            "metabokg.orchestrator.MetaIndex",
            lambda path, **kw: captured.update(path=path, **kw) or MagicMock(),
        )
        kg = MetaKG(db_path=tmp_path / "g.sqlite", vectors_path=tmp_path / "v.sqlite")
        _ = kg.index

        assert captured["path"] == tmp_path / "v.sqlite"
        assert "table" not in captured

    def test_index_property_is_cached(self, tmp_path, monkeypatch):
        calls = []
        monkeypatch.setattr(
            "metabokg.embed.SentenceTransformerEmbedder", lambda _m: MagicMock(dim=8)
        )
        monkeypatch.setattr(
            "metabokg.orchestrator.MetaIndex",
            lambda path, **kw: calls.append(path) or MagicMock(),
        )
        kg = MetaKG(db_path=tmp_path / "g.sqlite", vectors_path=tmp_path / "v.sqlite")
        _, _ = kg.index, kg.index
        assert len(calls) == 1


class TestRuntimeStatsIndexProbe:
    """`stats()` probes for the store by file, not by a LanceDB directory."""

    def test_absent_store_reports_no_index(self, kg_with_data):
        assert not kg_with_data.vectors_path.exists()
        stats = kg_with_data.get_stats()
        assert stats.indexed_rows is None
        assert stats.index_dim is None

    def test_probing_does_not_create_the_store(self, kg_with_data):
        kg_with_data.get_stats()
        assert not kg_with_data.vectors_path.exists()

    def test_present_store_is_read(self, kg_with_data):
        kg_with_data.vectors_path.parent.mkdir(parents=True, exist_ok=True)
        kg_with_data.vectors_path.touch()
        kg_with_data._index = MagicMock()
        kg_with_data._index.stats.return_value = {"indexed_rows": 42, "dim": 384}

        stats = kg_with_data.get_stats()
        assert stats.indexed_rows == 42
        assert stats.index_dim == 384

    def test_a_failing_index_does_not_break_stats(self, kg_with_data):
        """Graph counts must still come back when the vector store is unreadable."""
        kg_with_data.vectors_path.parent.mkdir(parents=True, exist_ok=True)
        kg_with_data.vectors_path.touch()
        kg_with_data._index = MagicMock()
        kg_with_data._index.stats.side_effect = RuntimeError("corrupt store")

        stats = kg_with_data.get_stats()
        assert stats.indexed_rows is None
        assert stats.total_nodes > 0

    def test_build_stats_report_the_vectors_path(self, tmp_path):
        """MetaIndex.build's return dict is what `metabokg build` echoes."""
        from metabokg.index import MetaIndex

        idx = MetaIndex(tmp_path / "v.sqlite", embedder=MagicMock(dim=4))
        idx._backend = MagicMock()
        idx._backend.upsert.return_value = 0
        result = idx.build(MagicMock(all_nodes=lambda **_kw: []))
        assert result["vectors_path"] == str(tmp_path / "v.sqlite")
        assert "lancedb_dir" not in result
        assert "table" not in result


# ---------------------------------------------------------------------------
# Graph-only rebuild must not leave the previous graph's vectors behind
# ---------------------------------------------------------------------------

_KGML = """\
<?xml version="1.0"?>
<pathway name="path:hsa00010" org="hsa" number="00010"
         title="Glycolysis / Gluconeogenesis">
  <entry id="1" name="cpd:C00031" type="compound">
    <graphics name="D-Glucose" type="circle"/>
  </entry>
  <entry id="2" name="cpd:C00022" type="compound">
    <graphics name="Pyruvate" type="circle"/>
  </entry>
  <reaction id="4" name="rn:R00200" type="irreversible">
    <substrate name="cpd:C00031"/>
    <product name="cpd:C00022"/>
  </reaction>
</pathway>
"""


class _StubEmbedder:
    """Model-free embedder: every text maps to the same unit vector."""

    dim = 4

    def embed_texts(self, texts, encode_batch_size=32):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, query):
        return [1.0, 0.0, 0.0, 0.0]


class TestGraphOnlyRebuild:
    """`metabokg build --no-index` wipes the graph; the old vectors must go too."""

    @pytest.fixture()
    def indexed_kg(self, kg_with_data, tmp_path):
        from metabokg.index import MetaIndex

        kg_with_data._index = MetaIndex(kg_with_data.vectors_path, embedder=_StubEmbedder())
        kg_with_data.index.build(kg_with_data.store, wipe=True)
        assert kg_with_data.query_pathway("glycolysis").hits
        data = tmp_path / "pathways"
        data.mkdir()
        (data / "hsa00010.xml").write_text(_KGML)
        return kg_with_data, data

    def _build(self, kg, data, *, wipe):
        kg.build(data, wipe=wipe, build_index=False, enrich=False, seed_kinetics=False)

    def test_wiped_rebuild_drops_the_index(self, indexed_kg):
        kg, data = indexed_kg
        self._build(kg, data, wipe=True)
        assert not kg.vectors_path.exists()
        with pytest.raises(FileNotFoundError):
            kg.query_pathway("glycolysis")

    def test_unwiped_rebuild_keeps_the_index(self, indexed_kg):
        kg, data = indexed_kg
        self._build(kg, data, wipe=False)
        assert kg.vectors_path.exists()
        assert kg.query_pathway("glycolysis").hits

    def test_drop_index_removes_sidecars_without_loading_a_model(self, kg_with_data):
        vectors = kg_with_data.vectors_path
        sidecar = vectors.parent / f"{vectors.name}-wal"
        vectors.touch()
        sidecar.touch()
        assert kg_with_data.drop_index() == [vectors, sidecar]
        assert kg_with_data._index is None
        assert kg_with_data.drop_index() == []
