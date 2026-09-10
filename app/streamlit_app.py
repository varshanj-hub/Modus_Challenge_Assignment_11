"""Streamlit UI.

Calls the pxrs modules directly rather than going through HTTP — the layering
already permits it, and it removes a moving part from the demo. The FastAPI
service exposes the same capabilities for programmatic access.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# On Streamlit Community Cloud, config lives in st.secrets rather than a
# .env file. Bridge it into os.environ before any pxrs module reads it,
# since pxrs.config.get_settings() is the single os.environ read point.
# Local Docker Compose runs have no secrets.toml, so st.secrets is empty
# and this is a no-op — .env keeps working unchanged.
try:
    _secrets = st.secrets
except Exception:
    _secrets = {}
for _key in ("DATABASE_URL", "LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY",
             "EMBEDDING_MODEL", "RESOLUTION_THRESHOLD"):
    if _key not in os.environ and _key in _secrets:
        os.environ[_key] = str(_secrets[_key])

from pxrs.core.models import NodeType  # noqa: E402
from pxrs.db.repositories import (  # noqa: E402
    NodeRepository,
    QuarantineRepository,
    ScoreRepository,
)
from pxrs.graph import explain as explain_mod  # noqa: E402
from pxrs.graph import queries  # noqa: E402

st.set_page_config(page_title="Process x Role x Skill Intelligence",
                   layout="wide")

TYPE_COLOURS = {
    "industry": "#5F5E5A",
    "value_chain_stage": "#1D9E75",
    "process": "#378ADD",
    "activity": "#7F77DD",
    "role": "#D85A30",
    "skill": "#BA7517",
    "future_skill": "#D4537E",
    "ai_opportunity": "#639922",
}


@st.cache_resource
def repos():
    return NodeRepository(), ScoreRepository(), QuarantineRepository()


def render_graph(nodes: list[dict], edges: list[dict], height: int = 480):
    """Interactive graph via streamlit-agraph, with a table fallback."""
    try:
        from streamlit_agraph import Config, Edge, Node, agraph
    except ImportError:
        st.info("Install streamlit-agraph for the interactive view.")
        st.dataframe(nodes, use_container_width=True)
        return None

    agraph_nodes = [
        Node(id=str(n["id"]),
             label=(n["name"][:38] + "...") if len(n["name"]) > 38 else n["name"],
             size=18 if n.get("type") == "role" else 13,
             color=TYPE_COLOURS.get(n.get("type"), "#888780"))
        for n in nodes
    ]
    agraph_edges = [
        Edge(source=str(e["source_id"]), target=str(e["target_id"]),
             label=str(e.get("rel", "")))
        for e in edges
    ]
    return agraph(
        nodes=agraph_nodes, edges=agraph_edges,
        config=Config(width="100%", height=height, directed=True,
                      physics=True, hierarchical=False),
    )


def score_badge(label: str, node_id: int, metric: str):
    record = ScoreRepository().get(node_id, metric)
    if not record:
        st.caption(f"{label}: not computed")
        return
    st.metric(label, f"{record['value']:.2f}")
    with st.expander(f"Why? — {label}"):
        detail = explain_mod.explain(node_id, metric)
        if detail is None:
            st.write("No explanation stored.")
            return
        st.code(detail.formula or "n/a", language="text")
        st.json(detail.inputs)
        if detail.contributors:
            st.caption("Contributing nodes")
            st.dataframe(detail.contributors, use_container_width=True)
        if detail.evidence:
            st.caption("Evidence")
            for source in detail.evidence:
                st.markdown(
                    f"- [{source['title'] or source['url']}]({source['url']}) "
                    f"· {source['source_type']} · retrieved "
                    f"{str(source['retrieved_at'])[:10]}"
                )


# ---------------------------------------------------------------- sidebar

st.sidebar.title("Intelligence graph")
try:
    stats = queries.graph_stats()
    st.sidebar.caption("Nodes")
    st.sidebar.json(stats["nodes"], expanded=False)
    st.sidebar.caption("Provenance")
    st.sidebar.json(stats["provenance"], expanded=False)
except Exception as exc:  # noqa: BLE001
    st.sidebar.error(f"Database unavailable: {exc}")
    st.stop()

view = st.sidebar.radio(
    "View",
    ["Navigate", "Cascade impact", "Rankings", "Submit new entity", "Review queue"],
)

# --------------------------------------------------------------- navigate

if view == "Navigate":
    st.header("Navigate the graph")
    st.caption(
        "Industry -> value chain -> process -> role -> skill. Select any "
        "level to see what it contains or connects to."
    )

    node_repo, _, _ = repos()
    kind = st.selectbox(
        "Start from",
        ["industry", "value_chain_stage", "process", "role", "skill"],
    )
    search = st.text_input("Filter by name", "")

    options = (node_repo.search_by_name(search, 50) if search
               else node_repo.list_by_type(NodeType(kind), limit=200))
    options = [n for n in options if n.type == kind] or options

    if not options:
        st.warning("Nothing found. Load the anchor data first.")
        st.stop()

    chosen = st.selectbox("Select", options,
                          format_func=lambda n: f"{n.name}  ·  #{n.id}")

    st.subheader(chosen.name)
    if chosen.description:
        st.write(chosen.description)
    st.caption(f"Provenance: {chosen.provenance} · ref: {chosen.external_ref}")

    if chosen.type == "industry":
        st.markdown("**Value chain stages**")
        stages = [a for a in queries.neighbours(chosen.id)
                 if a["direction"] == "out" and a["type"] == "value_chain_stage"]
        st.dataframe(stages, use_container_width=True)

    elif chosen.type == "value_chain_stage":
        st.markdown("**Processes in this stage**")
        procs = [a for a in queries.neighbours(chosen.id)
                if a["direction"] == "out" and a["type"] == "process"]
        st.dataframe(procs, use_container_width=True)

    elif chosen.type == "process":
        roles = queries.roles_for_process(chosen.id)
        st.markdown("**Affected roles** (via activity alignment)")
        st.dataframe(roles, use_container_width=True)
        if roles:
            st.caption(
                "Mean confidence reflects the derived PCF-to-O*NET alignment. "
                "Lower values mean the link is less certain."
            )

    elif chosen.type == "role":
        left, right = st.columns(2)
        with left:
            score_badge("AI exposure", chosen.id, "ai_exposure")
        with right:
            score_badge("Centrality", chosen.id, "centrality")

        st.markdown("**Processes**")
        st.dataframe(queries.processes_for_role(chosen.id),
                     use_container_width=True)
        st.markdown("**Activities**")
        st.dataframe(queries.activities_for_role(chosen.id),
                     use_container_width=True)
        st.markdown("**Skills and projected trajectory**")
        st.dataframe(queries.skills_for_role(chosen.id),
                     use_container_width=True)

    else:
        st.markdown("**Roles requiring this skill**")
        st.dataframe(queries.roles_for_skill(chosen.id),
                     use_container_width=True)

    with st.expander("Neighbourhood graph"):
        adjacent = queries.neighbours(chosen.id)[:40]
        node_ids = [chosen.id] + [a["node_id"] for a in adjacent]
        sub = queries.subgraph(node_ids)
        render_graph(sub["nodes"], sub["edges"])

# ---------------------------------------------------------------- cascade

elif view == "Cascade impact":
    st.header("Cascading impact")
    st.caption(
        "If AI automates this activity, what does it disrupt downstream? "
        "Computed by graph traversal, not generated."
    )

    node_repo, _, _ = repos()
    search = st.text_input("Find an activity", "")
    activities = (node_repo.search_by_name(search, 50) if search
                  else node_repo.list_by_type(NodeType.ACTIVITY, limit=150))
    activities = [a for a in activities if a.type == "activity"]

    if not activities:
        st.warning("No activities found.")
        st.stop()

    chosen = st.selectbox("Activity", activities,
                          format_func=lambda n: f"{n.name}  ·  #{n.id}")
    depth = st.slider("Maximum depth", 1, 5, 3)
    threshold = st.slider("Minimum edge confidence", 0.0, 1.0,
                          queries.default_min_confidence(), 0.05)

    if st.button("Run cascade", type="primary"):
        affected = queries.cascade(chosen.id, depth, threshold)
        if not affected:
            st.info(
                "Nothing downstream at this confidence. Either the activity "
                "has no alignment yet, or the threshold is too high."
            )
        else:
            by_type: dict[str, int] = {}
            for row in affected:
                by_type[row["type"]] = by_type.get(row["type"], 0) + 1
            st.success(f"{len(affected)} nodes affected — {by_type}")
            st.dataframe(affected, use_container_width=True)
            sub = queries.subgraph([chosen.id] + [r["node_id"] for r in affected])
            render_graph(sub["nodes"], sub["edges"], height=560)

    score_badge("Cascade severity", chosen.id, "cascade_severity")
    score_badge("Automation potential", chosen.id, "automation_potential")

# --------------------------------------------------------------- rankings

elif view == "Rankings":
    st.header("Rankings")
    metric = st.selectbox("Metric", [
        "ai_exposure", "automation_potential", "cascade_severity",
        "centrality", "reskilling_pressure",
    ])
    rows = ScoreRepository().top(metric, limit=20)
    if not rows:
        st.info("No scores computed yet. Run scripts/compute_scores.py.")
    else:
        st.dataframe(rows, use_container_width=True)
        picked = st.number_input("Explain node id", min_value=0, step=1, value=0)
        if picked:
            detail = explain_mod.explain(int(picked), metric)
            if detail:
                st.code(detail.formula or "", language="text")
                st.json(detail.as_dict())
            else:
                st.warning("No score stored for that node and metric.")

# ----------------------------------------------------------------- submit

elif view == "Submit new entity":
    st.header("Submit a new entity")
    st.caption(
        "This is the same pipeline that loaded the seed data. Watch the "
        "stages: research, extract, resolve, link, score."
    )

    name = st.text_input("Name", placeholder="e.g. Manage vendor SLA disputes")
    kind = st.selectbox("Type", ["process", "role", "skill"])

    if st.button("Ingest", type="primary") and name:
        from pxrs.pipeline.stages import IngestPipeline

        progress = st.empty()
        with st.spinner("Running pipeline..."):
            result = IngestPipeline().run(name, NodeType(kind))

        if result.error:
            st.error(result.error)
        else:
            st.success(f"Completed as node #{result.node_id}")
        for step in result.trace:
            progress.write(f"· {step}")
        st.json(result.as_dict())

        if result.node_id:
            st.markdown("**Where it landed in the graph**")
            adjacent = queries.neighbours(result.node_id)[:30]
            sub = queries.subgraph(
                [result.node_id] + [a["node_id"] for a in adjacent]
            )
            render_graph(sub["nodes"], sub["edges"])

# ------------------------------------------------------------------ review

else:
    st.header("Review queue")
    st.caption(
        "Links below the confidence threshold are quarantined rather than "
        "written. This is the human-in-the-loop step."
    )
    repo = QuarantineRepository()
    st.json(repo.stats())

    for item in repo.pending(40):
        with st.expander(
            f"#{item['id']} · {item['kind']} · "
            f"confidence {item['confidence'] or 0:.2f}"
        ):
            st.write(item["reason"])
            st.json(item["payload"])
            left, right = st.columns(2)
            if left.button("Accept", key=f"a{item['id']}"):
                repo.resolve(item["id"], "accepted")
                st.rerun()
            if right.button("Reject", key=f"r{item['id']}"):
                repo.resolve(item["id"], "rejected")
                st.rerun()
