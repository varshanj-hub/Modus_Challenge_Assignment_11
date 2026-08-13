CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS onet_raw;
CREATE SCHEMA IF NOT EXISTS pcf_raw;

CREATE TYPE node_type AS ENUM (
  'industry',
  'value_chain_stage',
  'process',
  'activity',
  'role',
  'skill',
  'future_skill',
  'ai_opportunity'
);

CREATE TYPE relation AS ENUM (
  'contains',
  'performs',
  'requires',
  'enables',
  'impacts',
  'transitions_to',
  'aligns_with'
);

CREATE TYPE provenance AS ENUM ('anchor', 'derived', 'user_submitted');

CREATE TYPE job_stage AS ENUM (
  'queued', 'researching', 'extracting', 'resolving',
  'linking', 'scoring', 'complete', 'failed'
);

CREATE TABLE nodes (
  id           BIGSERIAL PRIMARY KEY,
  type         node_type   NOT NULL,
  name         TEXT        NOT NULL,
  description  TEXT,
  provenance   provenance  NOT NULL DEFAULT 'derived',
  external_ref TEXT,
  attributes   JSONB       NOT NULL DEFAULT '{}'::jsonb,
  embedding    vector(384),
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT nodes_name_not_blank CHECK (length(btrim(name)) > 0),
  CONSTRAINT nodes_name_bounded   CHECK (length(name) <= 500)
);

CREATE UNIQUE INDEX nodes_external_ref_uq ON nodes (type, external_ref)
  WHERE external_ref IS NOT NULL;
CREATE INDEX nodes_type_idx  ON nodes (type);
CREATE INDEX nodes_name_trgm ON nodes USING gin (name gin_trgm_ops);
CREATE INDEX nodes_attrs_idx ON nodes USING gin (attributes);

CREATE TABLE edges (
  id          BIGSERIAL PRIMARY KEY,
  source_id   BIGINT      NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  target_id   BIGINT      NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  rel         relation    NOT NULL,
  weight      REAL        NOT NULL DEFAULT 1.0,
  confidence  REAL        NOT NULL DEFAULT 1.0,
  provenance  provenance  NOT NULL DEFAULT 'derived',
  method      TEXT,
  attributes  JSONB       NOT NULL DEFAULT '{}'::jsonb,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT edges_no_self      CHECK (source_id <> target_id),
  CONSTRAINT edges_conf_range   CHECK (confidence >= 0 AND confidence <= 1),
  CONSTRAINT edges_weight_range CHECK (weight >= 0 AND weight <= 100)
);

CREATE UNIQUE INDEX edges_uq ON edges (source_id, target_id, rel);
CREATE INDEX edges_src_idx  ON edges (source_id, rel);
CREATE INDEX edges_tgt_idx  ON edges (target_id, rel);
CREATE INDEX edges_conf_idx ON edges (confidence);

CREATE TABLE sources (
  id           BIGSERIAL PRIMARY KEY,
  url          TEXT,
  title        TEXT,
  source_type  TEXT        NOT NULL DEFAULT 'web',
  excerpt      TEXT,
  retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  embedding    vector(384)
);

CREATE INDEX sources_url_idx  ON sources (url);
CREATE INDEX sources_type_idx ON sources (source_type);

CREATE TABLE evidence (
  id         BIGSERIAL PRIMARY KEY,
  node_id    BIGINT REFERENCES nodes(id) ON DELETE CASCADE,
  edge_id    BIGINT REFERENCES edges(id) ON DELETE CASCADE,
  source_id  BIGINT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  note       TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT evidence_one_target CHECK (num_nonnulls(node_id, edge_id) = 1)
);

CREATE INDEX evidence_node_idx ON evidence (node_id);
CREATE INDEX evidence_edge_idx ON evidence (edge_id);

CREATE TABLE scores (
  id          BIGSERIAL PRIMARY KEY,
  node_id     BIGINT      NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  metric      TEXT        NOT NULL,
  value       REAL        NOT NULL,
  inputs      JSONB       NOT NULL DEFAULT '{}'::jsonb,
  formula     TEXT,
  computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT scores_value_range CHECK (value >= 0 AND value <= 1)
);

CREATE UNIQUE INDEX scores_uq  ON scores (node_id, metric);
CREATE INDEX scores_metric_idx ON scores (metric, value DESC);

CREATE TABLE quarantine (
  id         BIGSERIAL PRIMARY KEY,
  job_id     BIGINT,
  kind       TEXT    NOT NULL DEFAULT 'resolution',
  payload    JSONB   NOT NULL,
  reason     TEXT    NOT NULL,
  confidence REAL,
  resolved   BOOLEAN NOT NULL DEFAULT false,
  decision   TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX quarantine_open_idx ON quarantine (resolved, created_at DESC);

CREATE TABLE jobs (
  id         BIGSERIAL PRIMARY KEY,
  input_type node_type   NOT NULL,
  input_name TEXT        NOT NULL,
  stage      job_stage   NOT NULL DEFAULT 'queued',
  attempts   INT         NOT NULL DEFAULT 0,
  error      TEXT,
  result     JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX jobs_stage_idx ON jobs (stage, created_at);

CREATE TABLE llm_calls (
  id            BIGSERIAL PRIMARY KEY,
  job_id        BIGINT,
  component     TEXT    NOT NULL,
  model         TEXT,
  prompt_tokens INT,
  output_tokens INT,
  latency_ms    INT,
  ok            BOOLEAN NOT NULL DEFAULT true,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX llm_calls_component_idx ON llm_calls (component, created_at DESC);

CREATE TABLE audit_log (
  id         BIGSERIAL PRIMARY KEY,
  event      TEXT        NOT NULL,
  detail     JSONB       NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX audit_event_idx ON audit_log (event, created_at DESC);
