"""
metabokg.py — MetaKG: top-level orchestrator for the metabolic knowledge graph.

Owns the full pipeline:
    data_dir → MetabolicGraph → MetaStore → MetaIndex → query results

Author: Eric G. Suchanek, PhD

"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from kg_utils.stats import kg_stats
from kg_utils.validation import MAX_HOP, MAX_MAX_NODES, bounded_int

from metabokg.enrich import EnrichStats
from metabokg.enrich import enrich as _enrich
from metabokg.graph import MetabolicGraph
from metabokg.index import MetaIndex
from metabokg.kinetics_fetch import seed_kinetics as _seed_kinetics
from metabokg.simulate import (
    FBAResult,
    MetabolicSimulator,
    ODEResult,
    SimulationConfig,
    WhatIfScenario,
)
from metabokg.store import DEFAULT_DB, MetaStore, graph_is_built

# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class MetabolicBuildStats:
    """
    Statistics returned by :meth:`MetaKG.build`.

    :param data_root: Data directory that was parsed.
    :param db_path: Path to the SQLite database.
    :param total_nodes: Total nodes written to SQLite.
    :param total_edges: Total edges written to SQLite.
    :param node_counts: Node counts by kind.
    :param edge_counts: Edge counts by relation.
    :param xref_rows: Number of xref index entries built.
    :param indexed_rows: Number of nodes embedded into the vector store.
    :param index_dim: Embedding dimension.
    :param parse_errors: List of files that failed to parse.
    """

    data_root: str
    db_path: str
    total_nodes: int
    total_edges: int
    node_counts: dict[str, int]
    edge_counts: dict[str, int]
    xref_rows: int = 0
    indexed_rows: int | None = None
    index_dim: int | None = None
    parse_errors: list[dict] | None = None
    enrich_stats: EnrichStats | None = None

    def to_dict(self) -> dict:
        """Serialise to a plain dict."""
        d = {
            "data_root": self.data_root,
            "db_path": self.db_path,
            "total_nodes": self.total_nodes,
            "total_edges": self.total_edges,
            "node_counts": self.node_counts,
            "edge_counts": self.edge_counts,
            "xref_rows": self.xref_rows,
            "indexed_rows": self.indexed_rows,
            "index_dim": self.index_dim,
            "parse_errors": self.parse_errors or [],
        }
        if self.enrich_stats is not None:
            d["enrich_stats"] = {
                "reactions_from_graph": self.enrich_stats.reactions_from_graph,
                "compounds_from_tsv": self.enrich_stats.compounds_from_tsv,
                "reactions_from_tsv": self.enrich_stats.reactions_from_tsv,
            }
        return d

    def __str__(self) -> str:
        lines = [
            f"data_root   : {self.data_root}",
            f"db_path     : {self.db_path}",
            f"nodes       : {self.total_nodes}  {self.node_counts}",
            f"edges       : {self.total_edges}  {self.edge_counts}",
            f"xref_rows   : {self.xref_rows}",
        ]
        if self.indexed_rows is not None:
            lines.append(f"indexed     : {self.indexed_rows} vectors  dim={self.index_dim}")
        if self.enrich_stats is not None:
            lines.append(f"enriched    : {self.enrich_stats}")
        if self.parse_errors:
            lines.append(f"parse_errors: {len(self.parse_errors)}")
        return "\n".join(lines)


@dataclass
class MetabolicRuntimeStats:
    """
    Statistics for the current state of the knowledge graph.

    :param total_nodes: Total nodes in the database.
    :param total_edges: Total edges in the database.
    :param node_counts: Node counts by kind.
    :param edge_counts: Edge counts by relation.
    :param indexed_rows: Number of nodes embedded in the vector index (if built).
    :param index_dim: Embedding dimension (if index exists).
    """

    total_nodes: int
    total_edges: int
    node_counts: dict[str, int]
    edge_counts: dict[str, int]
    indexed_rows: int | None = None
    index_dim: int | None = None

    def to_dict(self) -> dict:
        """Serialise to a plain dict."""
        return {
            "total_nodes": self.total_nodes,
            "total_edges": self.total_edges,
            "node_counts": self.node_counts,
            "edge_counts": self.edge_counts,
            "indexed_rows": self.indexed_rows,
            "index_dim": self.index_dim,
        }

    def __str__(self) -> str:
        node_str = ", ".join(f"{k}={v}" for k, v in sorted(self.node_counts.items()))
        edge_str = ", ".join(f"{k}={v}" for k, v in sorted(self.edge_counts.items()))
        lines = [
            f"nodes       : {self.total_nodes}  ({node_str})",
            f"edges       : {self.total_edges}  ({edge_str})",
        ]
        if self.indexed_rows is not None:
            lines.append(f"indexed     : {self.indexed_rows} vectors  dim={self.index_dim}")
        return "\n".join(lines)


@dataclass
class MetabolicQueryResult:
    """
    Result of a :meth:`MetaKG.query_pathway` search.

    :param query: Original query string.
    :param hits: Matching node dicts from the vector store + SQLite.
    """

    query: str
    hits: list[dict]

    def to_json(self, *, indent: int = 2) -> str:
        """Serialise to JSON string."""
        return json.dumps({"query": self.query, "hits": self.hits}, indent=indent)


@dataclass
class MetabolicPack:
    """
    Context-rich pack of metabolic entities matching a query.

    Bundles each matching node with its biological context (reactions,
    substrates, products, enzymes) into a structured document suitable
    for LLM context injection or downstream analysis.

    :param query: Original query string.
    :param sections: List of context dicts, one per unique matched node.
    """

    query: str
    sections: list[dict]

    def to_json(self, *, indent: int = 2) -> str:
        """Serialise to JSON string."""
        return json.dumps(
            {"query": self.query, "sections": self.sections}, indent=indent, default=str
        )

    def to_markdown(self) -> str:
        """Render as structured Markdown for LLM context injection."""
        lines: list[str] = [f"# MetaboKG Pack: {self.query!r}", ""]
        for sec in self.sections:
            kind = sec.get("kind", "node")
            name = sec.get("name") or sec.get("id", "?")
            node_id = sec.get("id", "")
            lines.append(f"## {name} `[{kind}]`")
            lines.append(f"**ID:** `{node_id}`")
            if sec.get("description"):
                lines.append(f"**Description:** {sec['description']}")
            if sec.get("formula"):
                lines.append(f"**Formula:** {sec['formula']}")
            if sec.get("ec_number"):
                lines.append(f"**EC:** {sec['ec_number']}")

            if kind == "pathway" and sec.get("reactions"):
                lines.append("")
                lines.append(f"**Reactions ({len(sec['reactions'])}):**")
                for rxn in sec["reactions"]:
                    rxn_name = rxn.get("name") or rxn.get("id", "?")
                    subs = ", ".join(
                        f"{s['name']} (×{s['stoich']})" for s in rxn.get("substrates", [])
                    )
                    prods = ", ".join(
                        f"{p['name']} (×{p['stoich']})" for p in rxn.get("products", [])
                    )
                    enzs = ", ".join(
                        f"{e['name']} [{e.get('role', 'CATALYZES')}]"
                        for e in rxn.get("enzymes", [])
                    )
                    lines.append(f"- **{rxn_name}**")
                    if subs:
                        lines.append(f"  - Substrates: {subs}")
                    if prods:
                        lines.append(f"  - Products: {prods}")
                    if enzs:
                        lines.append(f"  - Enzymes: {enzs}")

            elif kind == "reaction":
                for role, key in (("Substrates", "substrates"), ("Products", "products")):
                    items = sec.get(key, [])
                    if items:
                        parts = ", ".join(f"{n['name']} (×{n['stoich']})" for n in items)
                        lines.append(f"**{role}:** {parts}")
                enzymes = sec.get("enzymes", [])
                if enzymes:
                    lines.append(
                        "**Enzymes:** "
                        + ", ".join(f"{e['name']} [{e.get('role', 'CATALYZES')}]" for e in enzymes)
                    )

            elif kind == "compound" and sec.get("reactions"):
                lines.append(
                    "**Participates in:** "
                    + ", ".join(r.get("name") or r.get("id", "?") for r in sec["reactions"])
                )

            elif kind == "enzyme" and sec.get("reactions"):
                lines.append(
                    "**Catalyzes:** "
                    + ", ".join(r.get("name") or r.get("id", "?") for r in sec["reactions"])
                )

            lines.append("")
        return "\n".join(lines)

    def save(self, path: str | Path, *, fmt: str = "md") -> None:
        """
        Write this pack to *path*.

        :param path: Output file path.
        :param fmt: ``"md"`` (default) for Markdown or ``"json"`` for JSON.
        """
        content = self.to_markdown() if fmt == "md" else self.to_json()
        Path(path).write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# MetaKG — orchestrator
# ---------------------------------------------------------------------------


class MetaKG:
    """
    Top-level orchestrator for the metabolic knowledge graph.

    Coordinates:

    * :class:`~metabokg.graph.MetabolicGraph` — file parsing
    * :class:`~metabokg.store.MetaStore` — SQLite persistence
    * :class:`~metabokg.index.MetaIndex` — sqlite-vec vector index

    Typical usage::

        kg = MetaKG(db_path=".metabokg/hsa.sqlite")
        stats = kg.build(data_dir="./pathway_files", wipe=True)
        print(stats)

        result = kg.query_pathway("glycolysis")
        print(result.to_json())

        rxn = kg.get_reaction("rxn:kegg:R00200")
        print(rxn)

    Changed in 0.10.0: ``lancedb_dir`` (a directory) became ``vectors_path``
    (a ``vectors.sqlite`` file), and the LanceDB-only ``table`` parameter was
    removed.  Both are breaking; there is no fallback.

    :param db_path: Path to the SQLite database.
    :param vectors_path: Path to the sqlite-vec vector store.
    :param model: Sentence-transformer model name for embeddings.
    """

    def __init__(
        self,
        db_path: str | Path | None = None,
        vectors_path: str | Path | None = None,
        *,
        model: str | None = None,
    ) -> None:
        """
        Initialise MetaKG and resolve paths.

        :param db_path: SQLite database path.  Defaults to ``METABOKG_DB``, then to
            ``data/hsa_pathways/.metabokg/hsa.sqlite``, as the commands do.
        :param vectors_path: sqlite-vec store.  Defaults to ``vectors.sqlite`` beside
            *db_path*; ``METABOKG_VECTORS`` is read only when *db_path* is omitted.
        :param model: Sentence-transformer model name.
        """
        from metabokg.embed import DEFAULT_MODEL

        if not db_path:
            db_path = os.environ.get("METABOKG_DB", DEFAULT_DB)
            vectors_path = vectors_path or os.environ.get("METABOKG_VECTORS")
        self.db_path = Path(db_path)
        self.vectors_path = (
            Path(vectors_path) if vectors_path else self.db_path.with_name("vectors.sqlite")
        )
        self.model_name = model or DEFAULT_MODEL

        self._store: MetaStore | None = None
        self._index: MetaIndex | None = None
        self._simulator: MetabolicSimulator | None = None

    # ------------------------------------------------------------------
    # Layer accessors (lazy)
    # ------------------------------------------------------------------

    @property
    def store(self) -> MetaStore:
        """SQLite persistence layer (lazy)."""
        if self._store is None:
            self._store = MetaStore(self.db_path)
        return self._store

    @property
    def index(self) -> MetaIndex:
        """sqlite-vec semantic index (lazy)."""
        if self._index is None:
            from metabokg.embed import SentenceTransformerEmbedder

            embedder = SentenceTransformerEmbedder(self.model_name)
            self._index = MetaIndex(self.vectors_path, embedder=embedder)
        return self._index

    @property
    def simulator(self) -> MetabolicSimulator:
        """Metabolic simulation engine (lazy)."""
        if self._simulator is None:
            self._simulator = MetabolicSimulator(self.store)
        return self._simulator

    def is_built(self) -> bool:
        """Whether the graph holds at least one node; the MCP server asks before serving it."""
        return graph_is_built(self.db_path)

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(
        self,
        data_dir: str | Path | None = None,
        *,
        wipe: bool = False,
        build_index: bool = True,
        enrich: bool = True,
        enrich_data_dir: str | Path | None = None,
        seed_kinetics: bool = True,
    ) -> MetabolicBuildStats:
        """
        Full pipeline: parse → SQLite → enrich → vectors → seed kinetics.

        :param data_dir: Directory of pathway files.  If omitted, only the
            SQLite → vector-store step is run (useful for re-indexing existing data).
        :param wipe: Clear existing data before writing.
        :param build_index: Whether to build the sqlite-vec vector index.
        :param enrich: Run name enrichment after parsing (Phase 1 always; Phase
            2 if KEGG name TSV files are present in *enrich_data_dir*).
        :param enrich_data_dir: Directory containing ``kegg_compound_names.tsv``
            and ``kegg_reaction_names.tsv``.  Defaults to the repo-level
            ``data/`` directory.
        :param seed_kinetics: Populate kinetic parameters from literature
            after building. Safe to call multiple times (idempotent by default).
        :return: :class:`MetabolicBuildStats`.
        """
        parse_errors: list[dict] = []

        if data_dir is not None:
            graph = MetabolicGraph(data_dir)
            graph.extract(force=wipe)
            nodes, edges = graph.result()
            parse_errors = graph.parse_errors
            self.store.write(nodes, edges, wipe=wipe)
            # A wiped graph invalidates the old vectors. With build_index the
            # index is rebuilt with wipe below; without it, drop the store so
            # a later query fails instead of seeding from the previous graph.
            if wipe and not build_index:
                self.drop_index()

        xref_rows = self.store.build_xref_index()

        enrich_result: EnrichStats | None = None
        if enrich:
            enrich_result = _enrich(self.store, enrich_data_dir)

        s = self.store.stats()

        idx_rows: int | None = None
        idx_dim: int | None = None
        if build_index:
            idx_stats = self.index.build(self.store, wipe=wipe)
            idx_rows = idx_stats["indexed_rows"]
            idx_dim = idx_stats["dim"]

        if seed_kinetics:
            self.seed_kinetics(force=wipe)

        return MetabolicBuildStats(
            data_root=str(data_dir) if data_dir else "",
            db_path=str(self.db_path),
            total_nodes=s["total_nodes"],
            total_edges=s["total_edges"],
            node_counts=s["node_counts"],
            edge_counts=s["edge_counts"],
            xref_rows=xref_rows,
            indexed_rows=idx_rows,
            index_dim=idx_dim,
            parse_errors=parse_errors,
            enrich_stats=enrich_result,
        )

    def drop_index(self) -> list[Path]:
        """
        Delete the vector index, closing it first. The graph is untouched.

        Removes the sqlite-vec store with its ``-wal``/``-shm``/``-journal``
        sidecars. :meth:`build` calls this when it wipes the graph without
        rebuilding the index. It never constructs :attr:`index`, which would
        load the embedding model.

        :return: The paths removed; empty when there was no index.
        """
        if self._index is not None:
            self._index.close()
        vectors = self.vectors_path
        removed: list[Path] = []
        for path in (
            vectors,
            *(vectors.parent / f"{vectors.name}-{s}" for s in ("wal", "shm", "journal")),
        ):
            if path.is_file():
                path.unlink()
                removed.append(path)
        return removed

    def enrich(self, data_dir: str | Path | None = None) -> EnrichStats:
        """
        Enrich node names in the existing graph without rebuilding.

        Runs Phase 1 (reaction labels from CATALYZES edges) and, if KEGG name
        TSV files are present, Phase 2 (compound and reaction names from
        downloaded KEGG lists).

        :param data_dir: Directory containing ``kegg_compound_names.tsv`` and
            ``kegg_reaction_names.tsv``.  Defaults to the repo-level ``data/``.
        :return: :class:`~metabokg.enrich.EnrichStats` with counts of updates.
        """
        return _enrich(self.store, data_dir)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def query_pathway(self, name: str, *, k: int = 8, hop: int = 0) -> MetabolicQueryResult:
        """
        Find metabolic pathways by name or description using semantic search.

        :param name: Pathway name or description (e.g. ``"glycolysis"``).
        :param k: Maximum results to return.
        :param hop: Graph hops to expand from seed results (0 = seeds only).
        :return: :class:`MetabolicQueryResult` with matching pathway nodes.
        """
        hits = self.index.search(name, k=k)
        results: list[dict] = []
        for h in hits:
            node = self.store.node(h.id)
            if node and node["kind"] == "pathway":
                cur = self.store._conn.execute(  # pylint: disable=protected-access
                    "SELECT COUNT(*) FROM meta_edges WHERE src=? AND rel='CONTAINS'",
                    (h.id,),
                )
                member_count = cur.fetchone()[0]
                results.append({**node, "_distance": h.distance, "member_count": member_count})
        if hop > 0:
            results = self.store.expand_hops(results, hop)
        return MetabolicQueryResult(query=name, hits=results)

    def query(
        self,
        text: str,
        *,
        k: int = 10,
        hop: int = 0,
        max_nodes: int | None = None,
        rels: tuple[str, ...] | list[str] | None = None,
    ) -> MetabolicQueryResult:
        """
        Semantic search across all indexed node kinds (compound, enzyme, pathway).

        Unlike :meth:`query_pathway`, this returns every matching node regardless
        of kind, making it suitable for general-purpose search.

        :param text: Natural-language query.
        :param k: Maximum semantic hits.
        :param hop: Graph hops to expand from seed results (0 = seeds only, 0-5).
        :param max_nodes: Most results, seeds first; ``None`` for no cap.
        :param rels: Relations to expand along; ``None`` for the default set.
        :return: :class:`MetabolicQueryResult` with matching nodes of any kind.
        :raises ValueError: If *hop* or *max_nodes* is out of range.
        """
        bounded_int("hop", hop, 0, MAX_HOP)
        if max_nodes is not None:
            bounded_int("max_nodes", max_nodes, 1, MAX_MAX_NODES)
        hits = self.index.search(text, k=k)
        results: list[dict] = []
        for h in hits:
            node = self.store.node(h.id)
            if node:
                results.append({**node, "_distance": h.distance})
        if hop > 0:
            if rels:
                results = self.store.expand_hops(results, hop, rels=tuple(rels))
            else:
                results = self.store.expand_hops(results, hop)
        if max_nodes is not None:
            results = results[:max_nodes]
        return MetabolicQueryResult(query=text, hits=results)

    def pack(
        self,
        text: str,
        *,
        k: int = 8,
        hop: int = 1,
        max_rxn_per_pathway: int = 30,
        max_nodes: int | None = None,
        rels: tuple[str, ...] | list[str] | None = None,
    ) -> MetabolicPack:
        """
        Build a context-rich pack of metabolic entities matching *text*.

        Runs semantic search + graph expansion, then fetches full biological
        context for each hit node (reactions, substrates, products, enzymes).
        The result is structured for LLM context injection or analysis.

        :param text: Natural-language query.
        :param k: Seed results from vector search.
        :param hop: Graph hops to expand from seeds (default 1).
        :param max_rxn_per_pathway: Cap on reactions shown per pathway section.
        :param max_nodes: Most sections; ``None`` for no cap.
        :param rels: Relations to expand along; ``None`` for the default set.
        :return: :class:`MetabolicPack` with context-enriched sections.
        """
        hits = self.query(text, k=k, hop=hop, max_nodes=max_nodes, rels=rels).hits

        # Deduplicate while preserving order; sort pathways first
        _kind_order = {"pathway": 0, "reaction": 1, "compound": 2, "enzyme": 3}
        seen: dict[str, dict] = {}
        for h in hits:
            nid = h.get("id")
            if nid and nid not in seen:
                seen[nid] = h
        ordered = sorted(seen.values(), key=lambda n: _kind_order.get(n.get("kind", ""), 9))

        sections: list[dict] = []
        for node in ordered:
            kind = node.get("kind", "")
            nid = node["id"]

            if kind == "pathway":
                rxn_edges = self.store.query_edges(src=nid, rel="CONTAINS")
                reactions = []
                for edge in rxn_edges[:max_rxn_per_pathway]:
                    detail = self.store.reaction_detail(edge["dst"])
                    if detail:
                        reactions.append(detail)
                sections.append({**node, "reactions": reactions})

            elif kind == "reaction":
                detail = self.store.reaction_detail(nid)
                sections.append(detail if detail else node)

            elif kind == "compound":
                compound = self.get_compound(nid)
                sections.append(compound if compound else node)

            elif kind == "enzyme":
                rxn_edges = self.store.query_edges(dst=nid, rel="CATALYZES")
                rxns = [self.store.node(e["src"]) for e in rxn_edges]
                sections.append({**node, "reactions": [r for r in rxns if r]})

            else:
                sections.append(node)

        return MetabolicPack(query=text, sections=sections)

    def node(self, node_id: str) -> dict | None:
        """
        Fetch one node of the graph by its stable ID.

        Reads the graph only; never loads the embedding model.

        :param node_id: Node ID, e.g. ``"cpd:kegg:C00031"``.
        :return: Node dict, or ``None`` if there is no such node.
        """
        return self.store.node(node_id)

    def neighbors(
        self,
        node_id: str,
        *,
        rels: tuple[str, ...] | list[str] | None = None,
        direction: str = "both",
        limit: int = 50,
    ) -> dict[str, Any] | None:
        """
        Return a node's one-hop neighbourhood: its edges and the nodes at their far ends.

        The same contract as :meth:`kg_utils.pipeline.KGModule.neighbors`: a
        pathway's reactions, a reaction's substrates, products and enzymes, a
        compound's reactions. Reads the graph only; never loads the model.

        :param node_id: The node whose neighbours to return.
        :param rels: Relation types to follow, or ``None`` for all of them.
        :param direction: ``"out"``, ``"in"`` or ``"both"``.
        :param limit: Maximum number of edges, between 1 and 500.
        :return: ``{"node": ..., "edges": [...], "nodes": [...]}``, ``nodes``
            holding each distinct far-end node that exists, in edge order;
            ``None`` if *node_id* is not in the graph, matching :meth:`node`.
        :raises ValueError: On an empty *node_id*, an unknown *direction* or an
            out-of-range *limit*.
        """
        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("node_id must be a non-empty string")
        bounded_int("limit", limit, 1, MAX_MAX_NODES)
        if direction not in ("out", "in", "both"):
            raise ValueError(f"direction must be 'out', 'in' or 'both', got {direction!r}")
        node = self.store.node(node_id)
        if node is None:
            return None
        edges = self.store.edges_touching(
            node_id, direction=direction, rels=list(rels) if rels else None, limit=limit
        )
        seen: set[str] = set()
        nodes: list[dict] = []
        for e in edges:
            other = e["dst"] if e["src"] == node_id else e["src"]
            if other in seen:
                continue
            seen.add(other)
            far = self.store.node(other)
            if far is not None:
                nodes.append(far)
        return {"node": node, "edges": edges, "nodes": nodes}

    def get_compound(self, compound_id: str) -> dict | None:
        """
        Retrieve a compound node by internal or external ID.

        Accepts ``cpd:kegg:C00022``, shorthand ``kegg:C00022``, or a plain name.

        :param compound_id: Compound identifier.
        :return: Compound node dict with connected reactions, or ``None`` if not found.
        """
        nid = self.store.resolve_id(compound_id)
        if not nid:
            return None
        node = self.store.node(nid)
        if not node:
            return None

        reactions: list[dict] = []
        for edge in self.store.edges_of(nid):
            if edge["rel"] in ("SUBSTRATE_OF", "PRODUCT_OF"):
                rxn_id = edge["dst"] if edge["rel"] == "SUBSTRATE_OF" else edge["src"]
                rxn = self.store.node(rxn_id)
                if rxn:
                    reactions.append({**rxn, "role": edge["rel"]})

        return {**node, "reactions": reactions}

    def get_reaction(self, reaction_id: str) -> dict | None:
        """
        Retrieve a reaction node with full substrate/product/enzyme context.

        :param reaction_id: Reaction node ID or shorthand external ID.
        :return: Reaction detail dict or ``None`` if not found.
        """
        nid = self.store.resolve_id(reaction_id)
        if not nid:
            return None
        return self.store.reaction_detail(nid)

    def find_path(self, compound_a: str, compound_b: str, *, max_hops: int = 6) -> dict:
        """
        Find the shortest metabolic path between two compound nodes.

        :param compound_a: Source compound ID, shorthand, or name.
        :param compound_b: Target compound ID, shorthand, or name.
        :param max_hops: Maximum reaction steps (default 6).
        :return: Dict with ``path``, ``hops``, and ``edges`` keys,
                 or ``{"error": ..., "searched_hops": n}``.
        """
        a_id = self.store.resolve_id(compound_a)
        b_id = self.store.resolve_id(compound_b)
        if not a_id:
            return {"error": f"compound not found: {compound_a!r}"}
        if not b_id:
            return {"error": f"compound not found: {compound_b!r}"}
        return self.store.find_shortest_path(a_id, b_id, max_hops=max_hops)

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def seed_kinetics(self, force: bool = False) -> dict:
        """
        Seed the database with curated kinetic parameters from literature.

        Populates ``kinetic_parameters`` and ``regulatory_interactions`` tables
        with values from BRENDA, SABIO-RK, and published metabolic models.

        :param force: If ``True``, overwrite existing kinetic parameter rows.
        :return: Dict with ``kinetic_params_written`` and
            ``regulatory_interactions_written`` counts.
        """
        kp_count, ri_count = _seed_kinetics(self.store, force=force)
        return {
            "kinetic_params_written": kp_count,
            "regulatory_interactions_written": ri_count,
        }

    def simulate_fba(
        self,
        pathway_id: str | None = None,
        reaction_ids: list[str] | None = None,
        *,
        t_end: float = 100.0,
        t_points: int = 500,
        initial_concentrations: dict[str, float] | None = None,
        default_concentration: float = 1.0,
        objective_reaction: str | None = None,
        maximize: bool = True,
        flux_bounds: dict[str, tuple[float, float]] | None = None,
        vmax_overrides: dict[str, float] | None = None,
        vmax_factors: dict[str, float] | None = None,
    ) -> dict:
        """
        Run Flux Balance Analysis on the reactions in a pathway.

        :param pathway_id: Pathway node ID to scope reactions (e.g. ``"pwy:kegg:hsa00010"``).
        :param reaction_ids: Explicit list of reaction node IDs to include.
        :param objective_reaction: Reaction ID to optimise in FBA.  ``None`` maximises
            the sum of all fluxes (biomass proxy).
        :param maximize: If ``True`` (default) maximise the objective; else minimise.
        :param flux_bounds: Override reaction flux bounds ``{reaction_id: (lb, ub)}``.
        :return: Dict with ``status``, ``objective_value``, ``fluxes``, ``shadow_prices``, and ``message``.
        """
        config = SimulationConfig(
            pathway_id=pathway_id,
            reaction_ids=reaction_ids,
            t_end=t_end,
            t_points=t_points,
            initial_concentrations=initial_concentrations or {},
            default_concentration=default_concentration,
            objective_reaction=objective_reaction,
            maximize=maximize,
            flux_bounds=flux_bounds or {},
            vmax_overrides=vmax_overrides or {},
            vmax_factors=vmax_factors or {},
        )
        result = self.simulator.run_fba(config)
        return {
            "status": result.status,
            "objective_value": result.objective_value,
            "fluxes": result.fluxes,
            "shadow_prices": result.shadow_prices,
            "message": result.message,
        }

    def simulate_ode(
        self,
        pathway_id: str | None = None,
        reaction_ids: list[str] | None = None,
        *,
        t_end: float = 100.0,
        t_points: int = 500,
        initial_concentrations: dict[str, float] | None = None,
        default_concentration: float = 1.0,
        initial_concentrations_json: str | None = None,
        vmax_overrides: dict[str, float] | None = None,
        vmax_factors: dict[str, float] | None = None,
        ode_method: str = "BDF",
        ode_rtol: float = 1e-3,
        ode_atol: float = 1e-5,
        ode_max_step: float | None = None,
    ) -> dict:
        """
        Run kinetic ODE simulation using Michaelis-Menten rate equations.

        :param pathway_id: Pathway node ID to scope reactions.
        :param reaction_ids: Explicit list of reaction node IDs to include.
        :param t_end: End time for ODE integration (arbitrary time units, default 100).
        :param t_points: Number of time points to sample in ODE output (default 500).
        :param initial_concentrations: Map of ``{compound_id: mM}`` for ODE initial conditions.
        :param default_concentration: Default initial concentration (mM) for ODE runs (default 1.0).
        :param initial_concentrations_json: JSON string of ``{compound_id: mM}`` (alternative to dict).
        :param vmax_overrides: Override Vmax for specific reactions.
        :param vmax_factors: Multiply stored (or default) Vmax by a factor.
        :param ode_method: ODE solver method (default ``"BDF"``). Use ``"RK45"`` for
            non-stiff systems (NOT recommended for metabolic pathways, which are stiff);
            ``"Radau"`` as alternative for stiff systems.
        :param ode_rtol: ODE relative tolerance (default ``1e-3``; relaxed for stiff systems).
        :param ode_atol: ODE absolute tolerance in mM (default ``1e-5``; relaxed for convergence).
        :param ode_max_step: Maximum internal step size for ODE solver. ``None`` (default)
            lets the solver choose adaptively (recommended for stiff systems).
        :return: Dict with ``status``, ``t``, ``concentrations``, and ``message``.
        """
        # Parse JSON if provided
        if initial_concentrations_json:
            initial_concentrations = json.loads(initial_concentrations_json)

        config = SimulationConfig(
            pathway_id=pathway_id,
            reaction_ids=reaction_ids,
            t_end=t_end,
            t_points=t_points,
            initial_concentrations=initial_concentrations or {},
            default_concentration=default_concentration,
            vmax_overrides=vmax_overrides or {},
            vmax_factors=vmax_factors or {},
            ode_method=ode_method,
            ode_rtol=ode_rtol,
            ode_atol=ode_atol,
            ode_max_step=ode_max_step,
        )
        result = self.simulator.run_ode(config)
        return {
            "status": result.status,
            "t": result.t,
            "concentrations": result.concentrations,
            "message": result.message,
        }

    def simulate_whatif(
        self,
        scenario_json: str,
        pathway_id: str | None = None,
        reaction_ids: list[str] | None = None,
        *,
        mode: str = "fba",
        initial_concentrations: dict[str, float] | None = None,
        default_concentration: float = 1.0,
        t_end: float = 100.0,
        t_points: int = 500,
        ode_method: str = "BDF",
        ode_rtol: float = 1e-3,
        ode_atol: float = 1e-5,
        ode_max_step: float | None = None,
    ) -> dict:
        """
        Run baseline and perturbed simulations and return the difference.

        The scenario is a JSON object with optional keys:

        - ``name`` (str): Label for the scenario.
        - ``enzyme_knockouts`` (list[str]): Enzyme node IDs to silence.
        - ``enzyme_factors`` (dict[str, float]): Map enzyme ID → activity multiplier.
        - ``initial_conc_overrides`` (dict[str, float]): Override compound initial
          concentrations in mM (ODE mode only).

        :param scenario_json: JSON-encoded scenario object (see above).
        :param pathway_id: Pathway node ID to scope reactions.
        :param reaction_ids: Explicit list of reaction node IDs to include.
        :param mode: ``"fba"`` (default) or ``"ode"``.
        :param initial_concentrations: Map of ``{compound_id: mM}`` for ODE initial conditions.
        :param default_concentration: Default initial concentration (mM) for ODE runs (default 1.0).
        :param t_end: End time for ODE integration (default 100).
        :param t_points: Number of time points to sample (default 500).
        :param ode_method: ODE solver method (default ``"BDF"`` for stiff systems). Only used if ``mode="ode"``.
        :param ode_rtol: ODE relative tolerance (default ``1e-3``). Only used if ``mode="ode"``.
        :param ode_atol: ODE absolute tolerance in mM (default ``1e-5``). Only used if ``mode="ode"``.
        :param ode_max_step: Maximum internal step size for ODE solver (default ``None``; let solver choose).
            Only used if ``mode="ode"``.
        :return: Dict with ``baseline``, ``perturbed``, ``delta_fluxes``, ``delta_final_conc``, and ``mode``.
        :raises ValueError: If *mode* is not ``"fba"`` or ``"ode"``.
        """
        if mode not in ("fba", "ode"):
            raise ValueError(f"mode must be 'fba' or 'ode', got {mode!r}")

        scenario_data = json.loads(scenario_json)
        scenario = WhatIfScenario(
            name=scenario_data.get("name", "unnamed"),
            enzyme_knockouts=scenario_data.get("enzyme_knockouts", []),
            enzyme_factors=scenario_data.get("enzyme_factors", {}),
            initial_conc_overrides=scenario_data.get("initial_conc_overrides", {}),
        )

        config = SimulationConfig(
            pathway_id=pathway_id,
            reaction_ids=reaction_ids,
            t_end=t_end,
            t_points=t_points,
            initial_concentrations=initial_concentrations or {},
            default_concentration=default_concentration,
            ode_method=ode_method,
            ode_rtol=ode_rtol,
            ode_atol=ode_atol,
            ode_max_step=ode_max_step,
        )

        result = self.simulator.run_whatif(config, scenario, mode=mode)

        # Convert result to dict
        baseline_dict: dict[str, Any] = {}
        perturbed_dict: dict[str, Any] = {}

        if mode == "fba":
            baseline_fba = cast(FBAResult, result.baseline)
            perturbed_fba = cast(FBAResult, result.perturbed)
            baseline_dict = {
                "status": baseline_fba.status,
                "objective_value": baseline_fba.objective_value,
                "fluxes": baseline_fba.fluxes,
                "shadow_prices": baseline_fba.shadow_prices,
                "message": baseline_fba.message,
            }
            perturbed_dict = {
                "status": perturbed_fba.status,
                "objective_value": perturbed_fba.objective_value,
                "fluxes": perturbed_fba.fluxes,
                "shadow_prices": perturbed_fba.shadow_prices,
                "message": perturbed_fba.message,
            }
        else:  # mode == "ode"
            baseline_ode = cast(ODEResult, result.baseline)
            perturbed_ode = cast(ODEResult, result.perturbed)
            baseline_dict = {
                "status": baseline_ode.status,
                "t": baseline_ode.t,
                "concentrations": baseline_ode.concentrations,
                "message": baseline_ode.message,
            }
            perturbed_dict = {
                "status": perturbed_ode.status,
                "t": perturbed_ode.t,
                "concentrations": perturbed_ode.concentrations,
                "message": perturbed_ode.message,
            }

        return {
            "scenario_name": result.scenario_name,
            "baseline": baseline_dict,
            "perturbed": perturbed_dict,
            "delta_fluxes": result.delta_fluxes,
            "delta_final_conc": result.delta_final_conc,
            "mode": result.mode,
        }

    def get_stats(self) -> MetabolicRuntimeStats:
        """
        Get current knowledge graph statistics.

        :return: :class:`MetabolicRuntimeStats` with node/edge/index counts.
        """
        s = self.store.stats()

        indexed_rows: int | None = None
        index_dim: int | None = None

        # Get index stats if available
        if self._index is not None or self.vectors_path.exists():
            try:
                idx_stats = self.index.stats()
                indexed_rows = idx_stats.get("indexed_rows")
                index_dim = idx_stats.get("dim")
            except Exception:
                pass  # Index not available or error reading stats

        return MetabolicRuntimeStats(
            total_nodes=s["total_nodes"],
            total_edges=s["total_edges"],
            node_counts=s["node_counts"],
            edge_counts=s["edge_counts"],
            indexed_rows=indexed_rows,
            index_dim=index_dim,
        )

    def stats(self) -> dict[str, Any]:
        """
        Return live statistics in the fleet's stats shape.

        ``{"kind": "metabolic", "nodes": {"total", "by_kind"}, "edges":
        {"total", "by_rel"}}`` with ``pathway_count``, ``compound_count`` and
        ``reaction_count`` as extras (FLEET_STANDARDS, "KG stats shape").
        Reads the graph only; never loads the embedding model. Never raises:
        an unreadable store reports zero counts.

        :return: The statistics dict.
        """
        try:
            s = self.store.stats()
        except Exception:
            s = {}
        node_counts = s.get("node_counts", {})
        return kg_stats(
            "metabolic",
            node_counts,
            s.get("edge_counts", {}),
            pathway_count=node_counts.get("pathway", 0),
            compound_count=node_counts.get("compound", 0),
            reaction_count=node_counts.get("reaction", 0),
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        if self._store is not None:
            self._store.close()

    def __enter__(self) -> MetaKG:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return (
            f"MetaKG(db_path={self.db_path!r}, "
            f"vectors_path={self.vectors_path!r}, "
            f"model={self.model_name!r})"
        )
