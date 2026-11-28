-- Keyword Lab schema. Apply with: python migrate.py   (uses the direct, non-pooled connection)

-- Saved searches: meta = summary shown in history, data = all keyword rows.
create table if not exists kl_runs (
  id      text primary key,
  created timestamptz not null,
  meta    jsonb not null,
  data    jsonb not null
);
create index if not exists kl_runs_created on kl_runs (created desc);

-- v2: keyword rows stored zlib-compressed (~14x smaller writes and egress); `data` kept for older rows.
alter table kl_runs add column if not exists data_z bytea;
alter table kl_runs alter column data drop not null;

-- In-progress searches. The web app runs one pipeline step per request and keeps the state here between steps.
create table if not exists kl_jobs (
  id      text primary key,
  updated timestamptz not null default now(),
  job     jsonb not null
);
create index if not exists kl_jobs_updated on kl_jobs (updated);
