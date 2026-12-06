-- Run in the existing Supabase SQL Editor, after 004.
begin;
create table if not exists public.market_daily_cache (
    symbol text primary key check (symbol ~ '^[0-9A-Z]{6}$'),
    state jsonb not null check (jsonb_typeof(state)='object'),
    fetched_at timestamptz not null
);
create table if not exists public.ma256_scan_runs (
    run_key text primary key,
    scan jsonb not null check (jsonb_typeof(scan)='object'),
    created_at timestamptz not null default now()
);
alter table public.market_daily_cache enable row level security;
alter table public.ma256_scan_runs enable row level security;
revoke all on public.market_daily_cache, public.ma256_scan_runs from anon, authenticated;
grant select,insert,update on public.market_daily_cache, public.ma256_scan_runs to service_role;
-- Serialize scheduled workers (60-minute worker timeout, 90-minute lease).
create table if not exists public.market_scan_lock (
    id integer primary key check (id=1),
    owner uuid not null,
    expires_at timestamptz not null
);
alter table public.market_scan_lock enable row level security;
revoke all on public.market_scan_lock from anon, authenticated;
create or replace function public.claim_market_scan(p_owner uuid)
returns boolean language plpgsql security definer set search_path='' as $$
declare claimed integer;
begin
    insert into public.market_scan_lock(id,owner,expires_at)
    values(1,p_owner,now()+interval '90 minutes')
    on conflict(id) do update set owner=excluded.owner,expires_at=excluded.expires_at
    where public.market_scan_lock.expires_at<now()
    returning id into claimed;
    return claimed is not null;
end $$;
create or replace function public.release_market_scan(p_owner uuid)
returns void language sql security definer set search_path='' as $$
    delete from public.market_scan_lock where id=1 and owner=p_owner;
$$;
revoke all on function public.claim_market_scan(uuid), public.release_market_scan(uuid) from public,anon,authenticated;
grant execute on function public.claim_market_scan(uuid), public.release_market_scan(uuid) to service_role;
commit;
