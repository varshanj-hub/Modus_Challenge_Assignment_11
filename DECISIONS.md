# Decisions

Locked at the start of the build. Revisiting these mid-build is what kills
two-day projects.

**Assignment:** 11 — Process × Role × Skill Intelligence Graph.
Chosen because the core demonstration cannot be faked: a cascading-impact query
either traverses a real relationship model or it visibly does not.

**Industry:** IT services and enterprise IT operations.
Chosen over logistics because of direct working experience with IT incident
data at scale, which means extraction errors are recognisable rather than
merely plausible.

**Scope:** APQC PCF categories 8, 9, 13 → 862 elements. 25 O*NET IT occupations.
Defined in `config/scope.yml`; every loader reads from it.

**LLM:** Gemini free tier at ingestion only. Ollama is the documented fallback,
reachable by changing one environment variable.

**Datastore:** PostgreSQL with pgvector. One dependency delivering relational
integrity, recursive-CTE traversal and vector similarity. Chosen on the back of
a five-database benchmark across 1.5M records in prior work, not by default.

**Not using LangChain or LangGraph.** The pipeline is a fixed linear sequence
with one retry loop — no conditional routing, no autonomous agents. A graph
runtime would add abstraction without capability and would make the pipeline
stages less visible than explicit functions writing status rows. The LLM
surface needed here is one method with schema validation and retry.

**No authentication.** Single-tenant by design for evaluation. The schema is
tenant-ready; adding `tenant_id` with row-level security would isolate
customers without changing query logic.

**Synchronous pipeline.** Stages are discrete and the job record tracks
position, so a queue-backed worker is a substitution rather than a restructure.
