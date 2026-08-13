# Process × Role × Skill Intelligence Graph

**Modus Enterprise AI Build Challenge — Assignment 11**

Connected enterprise intelligence over IT services operations. Value chain
stages, processes, activities, roles and skills are modelled as a typed graph,
with AI-opportunity and future-change overlays derived on top.

---

## The central design decision

**Non-determinism is contained at ingestion.** LLMs run when data enters the
system; extraction is schema-validated and stored with its provenance. Query
time is deterministic SQL and pure-Python scoring.

The consequences are the point:

- Ask the same question twice, get the same answer twice.
- "Why does the system believe this?" returns a formula, its stored inputs and
  a source link — retrieved, not regenerated.
- No prompt-injection surface on the query path, because there is no prompt.
- Repeated questions cost nothing.

A query-time RAG design would make answers non-reproducible and cannot express
multi-hop impact, which is the core capability this assignment tests.

## What it answers

| Question | How |
|---|---|
| Select a process → affected roles | process → activity → aligned task → role |
| Select a role → processes and skills | reverse traversal, with O*NET importance |
| Select a skill → every role requiring it | indexed edge lookup |
| If AI automates this activity, what breaks? | recursive CTE with depth decay |
| Why that score? | stored formula + inputs + evidence |

## Data anchors

| Source | Licence | Supplies |
|---|---|---|
| APQC PCF 8.0 | Royalty-free with attribution | 3 stages, 165 processes, 694 activities |
| O*NET 30.3 | CC BY 4.0 (USDOL/ETA) | 25 roles, task statements, skill ratings |

Both are real, published, citable taxonomies. Only the join between them is
inferred — see "The hard part" below. Everything is marked `anchor`, `derived`
or `user_submitted` in the `provenance` column.

Attribution notices: `LICENCES.md`.

## The hard part

APQC and O*NET share no key. APQC gives process → activity; O*NET gives
role → task. Both halves are anchor-grade. The **only** inferred link in the
chain is the alignment in the middle:

```
process --contains--> PCF activity --aligns_with--> O*NET task <--performs-- role
                                    ^^^^^^^^^^^^
                                    derived, confidence-scored
```

Three signals, cheapest first: embedding similarity, token overlap, then LLM
verification for the ambiguous band only (~10–15% of pairs). Above the accept
threshold, link without asking. Below reject, discard. Links that stay
uncertain are quarantined for review, not written.

That banding is what keeps this affordable at scale, and the confidence value
is surfaced in the UI rather than hidden.

## Setup

Requires Docker and Python 3.11+.

```bash
docker compose up -d
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add your LLM_API_KEY
```

Anchor datasets are **not committed**. Download them:

- O*NET 30.3 SQL package — https://www.onetcenter.org/database.html
- APQC PCF 8.0 Cross Industry (Excel) — https://www.apqc.org/process-frameworks

Then build the graph:

```bash
export PYTHONPATH=.
./scripts/load_onet.sh ~/Downloads/db_30_3_mysql.zip   # staging
python scripts/load_onet.py                            # project into graph
python scripts/load_pcf.py ~/Downloads/K016808_APQC_PCF_8_0.xlsx
python scripts/embed_nodes.py                          # local model, batched
python scripts/classify_activities.py --limit 200      # the one LLM pass
python scripts/build_alignment.py                      # the bridge
python scripts/compute_scores.py                       # pure arithmetic
python scripts/generate_opportunities.py                # AI-opportunity overlay
python scripts/classify_transitions.py                  # future-change overlay
python scripts/compute_scores.py                       # reskilling_pressure needs transitions
```

Run it:

```bash
streamlit run app/streamlit_app.py                     # UI
uvicorn pxrs.api.main:app --reload                     # API, docs at /docs
```

Postgres listens on **5433** to avoid clashing with a local install. The schema
in `db/01_schema.sql` applies automatically on first container start; after
changing it, `docker compose down -v` to reset the volume.

## Tests

```bash
PYTHONPATH=. pytest tests/ -q
```

133 tests, no infrastructure required. Scoring, guardrails and alignment logic
are pure functions; the LLM is faked; every embedded SQL statement is parsed
against real PostgreSQL grammar via `pglast`, which catches malformed queries
without a live database.

## Evaluation

```bash
python eval/report.py --sample-alignment 50    # writes pairs to label
# fill the `correct` column with y/n
python eval/report.py                          # precision + Wilson interval
```

Alignment and extraction precision are measured against hand-labelled samples
and reported with confidence intervals, because 50 samples at ~80% carries
roughly ±11 points and stating a bare percentage would overclaim.

**The derived scores are not validated against ground truth**, because none
exists — no authoritative source states a role's AI exposure. What is validated
instead is that they are reproducible, fully decomposable into stored inputs,
and directionally sensible. A user can disagree with a score by inspecting its
derivation rather than having to trust it. See `SCORING.md`.

## Scope and limitations

**No authentication or multi-tenancy.** Single-tenant by design for evaluation.
The schema is tenant-ready — adding a `tenant_id` column with Postgres
row-level security would isolate customers without changing query logic.

**The pipeline is synchronous.** Stages are already discrete and the job record
already tracks position, so moving to a queue-backed worker is a substitution
rather than a restructure.

**`automation_potential` is the weakest link.** Every score rests on it, and it
blends a structural prior from O*NET skill ratings with an LLM judgement.
Both components are stored separately so the split is inspectable, and the
prior alone can be used by setting `weight_llm: 0` in `config/scoring.yml`.

**Out-of-domain input degrades gracefully, not silently.** Submit a
manufacturing process into an IT graph and the links will be weak — the correct
behaviour is low confidence, not an invented connection.

## Scaling

At 1,000 records nothing changes architecturally: ingestion throughput is bound
by API rate limits, not design, so add workers. Traversal is indexed and
depth-capped, so query cost grows with subgraph size rather than graph size.

At 100,000 the real bottleneck is not compute — it is **alignment precision**.
Pairwise embedding comparison degrades as the namespace grows. The fix is
blocking: partition candidates by type and coarse token overlap before
comparing embeddings, which cuts comparisons from quadratic to near-linear and
improves precision by removing implausible candidates before scoring. The
aligner's candidate generation is the single place that changes.

## Documentation

- `ARCHITECTURE.md` — module layout and why the boundaries sit where they do
- `SCORING.md` — every formula, written before the code
- `LICENCES.md` — attribution, library inventory, free-tier contingency
- `eval/RESULTS.md` — measured precision
