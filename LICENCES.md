# Licences and attribution

## Anchor datasets

Neither dataset is committed to this repository. Download them and pass the
paths to the loaders — see README.

### APQC Process Classification Framework 8.0 (Cross Industry)

Source: https://www.apqc.org/process-frameworks
Supplies: value chain stages, processes, activities, and process metrics.

APQC grants a perpetual, worldwide, royalty-free licence to use, copy, publish,
modify and create derivative works of the PCF, provided that all copies and
derivative works contain the copyright notice supplied with the framework. The
notice as distributed in the workbook's "Copyright and Attribution" sheet is
reproduced in full in `docs/apqc_attribution.txt` and must travel with any
derivative of this graph.

This application uses the cross-industry framework. Some industry-specific PCF
variants were co-developed with IBM and carry different licence terms included
in their own download files — check those before substituting one.

### O*NET 30.3 Database

Source: https://www.onetcenter.org/database.html
Supplies: occupations (roles), task statements (activities), skill importance
ratings, and alternate job titles.

This product uses public information provided by the U.S. Department of Labor,
Employment and Training Administration (USDOL/ETA). Content is licensed under
CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). The content has been
modified: occupations were filtered to a 25-code subset, task statements were
shortened for display, and the relationships were projected into a graph model.
USDOL/ETA has not approved, endorsed or tested these modifications.

O*NET® is a trademark of USDOL/ETA. Note that O*NET is used as an adjective —
never possessive, never plural.

## Software

Everything below is free and open source, and the whole stack runs locally.
No paid licence is required to reproduce or evaluate this application.

| Component | Version | Licence | Role |
|---|---|---|---|
| PostgreSQL | 16 | PostgreSQL Licence | Primary datastore |
| pgvector | 0.7+ | PostgreSQL Licence | Vector similarity |
| psycopg | 3.1+ | LGPL-3.0 | Database driver |
| FastAPI | 0.110+ | MIT | API layer |
| Uvicorn | 0.27+ | BSD-3-Clause | ASGI server |
| Pydantic | 2.6+ | MIT | Schema validation and guardrails |
| Streamlit | 1.32+ | Apache-2.0 | User interface |
| streamlit-agraph | 0.0.45+ | MIT | Interactive graph rendering |
| sentence-transformers | 2.5+ | Apache-2.0 | Embedding model runtime |
| all-MiniLM-L6-v2 | — | Apache-2.0 | Embedding model (local, 384-dim) |
| openpyxl | 3.1+ | MIT | PCF workbook parsing |
| httpx | 0.27+ | BSD-3-Clause | HTTP client |
| ddgs | 9.0+ | MIT | Web search |
| PyYAML | 6.0+ | MIT | Configuration |
| pytest | 8.0+ | MIT | Tests |
| pglast | 6.0+ | GPL-3.0 | SQL syntax validation (test-only) |
| Docker Compose | — | Apache-2.0 | Local orchestration |

## External services

**Google Gemini free tier** is the default LLM provider, used only at
ingestion — never at query time.

**What happens if it becomes paid or unavailable?**

The query path is unaffected: all intelligence is in Postgres, so navigation,
cascade analysis, scoring and explanations keep working. Only ingestion of new
records is blocked, and queued jobs resume when service returns because the
pipeline is idempotent.

The provider sits behind `pxrs/ai/llm.py:LLMAdapter`. Failing over to a local
model is a change to `LLM_PROVIDER` in the environment:

    LLM_PROVIDER=ollama
    LLM_MODEL=llama3.1

The embedding model is already local, so retrieval and entity resolution are
unaffected by any external outage.

**Wikipedia REST API** and **DuckDuckGo** are used for research. Both are
keyless. If either becomes unavailable, ingestion degrades to extraction
without fresh sources and records that fact rather than inventing evidence.

This risk is not hypothetical. OpenAlex was evaluated as a third research
source and was found to have moved to requiring API keys in early 2026 —
a reminder that free tiers change under you, which is why the fallback is
designed in rather than assumed.
