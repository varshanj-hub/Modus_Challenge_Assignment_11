# Architecture

## The five mandatory layers

```
UI            Streamlit + streamlit-agraph        app/
   ↕
API           FastAPI, 16 routes, OpenAPI at /docs  pxrs/api/
   ↕
AI            extraction, classification,           pxrs/ai/
              embeddings, verification              pxrs/pipeline/
   ↕
DATA          PostgreSQL: typed graph, pgvector,    pxrs/db/
              sources, evidence, scores             db/01_schema.sql
   ↕
RESEARCH      Wikipedia, DuckDuckGo,                pxrs/research/
              APQC PCF 8.0, O*NET 30.3              pxrs/loaders/
```

## Module layout

Dependencies point inward. `core` depends on nothing internal; everything may
depend on `core`. Nothing above `db` writes SQL. Nothing outside `ai` calls a
model provider.

```
pxrs/
├── config.py            Settings from env + scope.yml. Single entry point.
├── core/
│   ├── models.py        Domain types, relation domains. Pure. No imports.
│   └── schemas.py       Extraction schemas — the primary output guardrail.
├── db/
│   ├── connection.py    The only module that opens a connection.
│   └── repositories.py  All SQL against application tables. Bulk paths.
├── ai/
│   ├── llm.py           Provider adapter. Gemini + Ollama. Swap via env.
│   ├── embeddings.py    Local model behind an interface. Batched.
│   ├── extractor.py     Schema-driven extraction with grounding checks.
│   └── prompts/*.txt    Versioned files, not inline strings.
├── guardrails/
│   ├── input_validation.py   Submissions, injection scanning, untrusted text.
│   └── output_validation.py  Grounding, relation domains, cycles, ranges.
├── loaders/
│   ├── base.py          AnchorLoader interface.
│   ├── pcf.py           APQC. Parsing separated from persistence.
│   ├── onet.py          O*NET. Roles, tasks, skills, aliases.
│   └── anchor_sources.py  Registers the datasets themselves as evidence.
├── research/
│   ├── base.py          SourceClient interface + deterministic query planning.
│   ├── wikipedia.py     Keyless, cached.
│   └── web.py           DuckDuckGo, rate-limited, cached.
├── pipeline/
│   ├── aligner.py       PCF ↔ O*NET. The one inferred link. Load-bearing.
│   ├── stages.py        Ingestion: research → extract → resolve → link → score.
│   ├── opportunities.py AI-opportunity overlay.
│   └── transitions.py   Future-change overlay.
├── scoring/
│   ├── metrics.py       Pure functions. Zero I/O. Fully unit tested.
│   ├── registry.py      The I/O half: reads graph, writes scores + inputs.
│   └── config.py        Weights from YAML, never hardcoded.
├── graph/
│   ├── queries.py       Navigation + the recursive cascade CTE.
│   └── explain.py       Assembles formula + inputs + contributors + evidence.
└── api/                 Thin routes over the above.
```

## Why these boundaries

**`core` has no internal dependencies.** Domain types import anywhere without
pulling in a driver or a model client. This was enforced by a real failure:
`loaders/pcf.py` originally imported `NodeRepository` at module level and the
test suite refused to collect without `psycopg` installed. Parsing a
spreadsheet should not need a database driver. Same fix applied to `ai/llm.py`,
where the adapter *interface* was importing `httpx`.

**`scoring/metrics.py` has no I/O at all.** Every formula is a pure function
returning `(value, inputs)`. That pairing is what makes explanations
retrievable — `registry.py` persists the inputs, `explain.py` reads them back.
17 tests cover it with no infrastructure.

**One adapter per volatile dependency.** Model provider, embedder, and research
source each sit behind an interface, because those are the things most likely
to change or become unavailable.

**Prompts are files.** They diff in git, they are reviewable, and a model
change that needs prompt adjustment touches no Python.

## Guardrails

Input and output are handled separately.

**Input.** Three trust levels: user submissions (validated, length-capped,
injection-scanned), retrieved web text (sanitised, delimited, marked as data),
anchor data (shape-validated against SOC and PCF ID patterns).

**Output — where the real safety is.** Schema validation is the primary
control: `automation_potential` is a three-member enum, so a compromised
extraction can produce a *wrong* value but not an *arbitrary* one. That is a
structural guarantee, unlike a prompt instruction. Beyond that: grounding
checks verify a claim's terms appear in its cited source, relation domains
reject illegal type pairings, cycle detection guards containment, and scores
are clamped with NaN rejection.

**Honest limit:** the ingestion path is exposed. A successful injection could
produce a wrong classification within the allowed enum and a wrong
relationship. It cannot produce arbitrary output or execute anything. Because
no LLM runs at query time, the generation attack surface is confined to
ingestion.

## Extension points

| To add | Write | Touches |
|---|---|---|
| Model provider | `LLMAdapter` subclass | `ai/llm.py` registry |
| Research source | `SourceClient` subclass | `research/` |
| Anchor taxonomy | `AnchorLoader` subclass | `loaders/` |
| Metric | Pure function + registry entry | `scoring/` |
| Entity type | Enum value | `core/models.py`, schema |
| Pipeline stage | Function in the sequence | `pipeline/stages.py` |

Nodes carry a type and a JSONB attributes column; edges carry a relation type.
Traversal and cascade queries are written against the generic model, so they
pick up new types without modification.

## Testing strategy

| Layer | Approach | Count |
|---|---|---|
| Scoring | Pure functions, direct assertions | 17 |
| Guardrails | Injection fixtures, invariant cases | 24 |
| Extraction | Fake LLM: retry, fences, grounding, enums | 11 |
| Alignment | Pure scoring + bucketing | 14 |
| SQL | Every statement parsed by `pglast` | 49 |
| Wiring | Real call paths with in-memory fakes | 18 |
| PCF mapping | Hierarchy and cleanup functions | 8 |

The SQL parser tier is worth noting: it catches malformed queries — a bad
`WHERE` clause was found this way — without a live database, so the whole suite
runs in about a second with nothing installed but Python.
