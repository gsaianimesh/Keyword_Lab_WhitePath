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

-- Rank tracker -------------------------------------------------------------------------------
create table if not exists rt_projects (
  id           text primary key,
  name         text not null,
  domain       text not null,
  competitors  jsonb not null default '[]',
  country      text not null default 'in',
  lang         text not null default 'en',
  location     text,
  depth        int not null default 30,          -- check positions 1..depth (10 per Serper credit)
  created      timestamptz not null default now(),
  last_checked timestamptz,
  last_error   text
);

create table if not exists rt_keywords (
  id         bigserial primary key,
  project_id text not null references rt_projects(id) on delete cascade,
  keyword    text not null,
  volume     int,
  created    timestamptz not null default now(),
  unique (project_id, keyword)
);

-- One row per keyword per day; weekly checks build the history.
create table if not exists rt_checks (
  keyword_id  bigint not null references rt_keywords(id) on delete cascade,
  checked_on  date not null,
  position    int,          -- null = not found within the project's depth
  url         text,
  competitors jsonb,        -- {"competitor.com": position|null}
  serp        jsonb,        -- top 10 results at check time
  primary key (keyword_id, checked_on)
);
create index if not exists rt_checks_recent on rt_checks (checked_on);

-- v2: page-1 positions seen in each of the 3 samples (Google rotates result variants); position = median.
alter table rt_checks add column if not exists variants jsonb;

-- v3: desktop/mobile per project, credits used by the last check, weekly site authority, shared SERP cache.
alter table rt_projects add column if not exists device text not null default 'desktop';
alter table rt_projects add column if not exists last_credits int;

create table if not exists rt_site_metrics (
  project_id  text not null references rt_projects(id) on delete cascade,
  fetched_on  date not null,
  dr          int,
  ref_domains int,
  backlinks   int,
  primary key (project_id, fetched_on)
);

-- Google top-10 URLs per keyword/country, shared by everyone for 14 days: the same keyword gets the
-- same difficulty score in every search, and nobody pays Serper twice for it.
create table if not exists kl_serp (
  key     text primary key,
  urls    jsonb not null,
  fetched timestamptz not null default now()
);

-- v4: who did what. One row per action (sign-in, search, export, rank tracker change), newest first.
create table if not exists kl_activity (
  id          bigserial primary key,
  at          timestamptz not null default now(),
  email       text,
  name        text,
  action      text not null,
  target_kind text,
  target_id   text,
  label       text,
  detail      jsonb
);
create index if not exists kl_activity_at on kl_activity (at desc);
create index if not exists kl_activity_target on kl_activity (target_kind, target_id, at desc);
create index if not exists kl_activity_email on kl_activity (email, at desc);
alter table rt_projects add column if not exists created_by jsonb;
