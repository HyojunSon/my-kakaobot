-- Run once in the existing Supabase project's SQL Editor.
-- Delivery state only. Does not change drawings, editors or watchlists.
begin;
create table if not exists public.telegram_deliveries (
    run_key text primary key check (length(run_key) between 1 and 160),
    status text not null check (status in ('running','sent','empty','failed','uncertain')),
    owner_id uuid not null,
    lease_expires_at timestamptz not null,
    messages jsonb check (messages is null or jsonb_typeof(messages) = 'array'),
    next_part integer not null default 0 check (next_part >= 0),
    inflight_part integer check (inflight_part is null or inflight_part >= 0),
    message_ids jsonb not null default '[]'::jsonb check (jsonb_typeof(message_ids) = 'array'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
alter table public.telegram_deliveries enable row level security;
revoke all on public.telegram_deliveries from anon, authenticated;
grant select,insert,update on public.telegram_deliveries to service_role;
comment on table public.telegram_deliveries is
    'Server-only scheduled Telegram deliveries. An uncertain in-flight send is never automatically retried.';
commit;
