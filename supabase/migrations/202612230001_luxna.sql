-- Apply once to the existing Luxna schema, after preflight and backup.
begin;
set local lock_timeout = '5s';

alter table public.journal_entry
  add column version integer not null default 1,
  add column request_id uuid unique,
  add constraint journal_calendar_date check
    (date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' and date::date is not null);
alter table public.chat_messages
  add column request_id uuid unique,
  add constraint chat_entry_ref foreign key (entry_id)
    references public.journal_entry(id) on delete set null;
alter table public.push_subscriptions alter column endpoint set not null;

-- The Flask service is the only database client. No direct browser access.
revoke all on public.journal_entry, public.chat_messages, public.app_settings,
  public.push_subscriptions from public, anon, authenticated;

-- One row per device. Retain neither chat bodies nor subscription keys here.
create table public.push_jobs (
  id uuid primary key default gen_random_uuid(),
  subscription_id uuid not null references public.push_subscriptions on delete cascade,
  recipient text not null,
  kind text not null check (kind in ('message','reminder','entry','test')),
  entry_id bigint references public.journal_entry on delete cascade,
  chat_id bigint references public.chat_messages on delete cascade,
  attempts integer not null default 0,
  available_at timestamptz not null default now(),
  expires_at timestamptz not null default now() + interval '1 hour',
  lease uuid
);
create index push_due on public.push_jobs(available_at);
create index push_device on public.push_jobs(subscription_id);

-- Only explicitly staged or superseded paths may be collected.
create table public.media_cleanup (
  path text primary key,
  available_at timestamptz not null default now() + interval '1 day'
);
alter table public.push_jobs enable row level security;
alter table public.media_cleanup enable row level security;
revoke all on public.push_jobs, public.media_cleanup from public, anon, authenticated;
grant select,insert,update,delete on public.push_jobs, public.media_cleanup to service_role;

create function public.luxna_journal_changed() returns trigger
language plpgsql set search_path = '' as $$
begin
  if tg_op in ('UPDATE','DELETE') and old.storage_path is not null
     and (tg_op = 'DELETE' or old.storage_path is distinct from new.storage_path) then
    insert into public.media_cleanup(path) values(old.storage_path)
    on conflict(path) do update set available_at = excluded.available_at;
  end if;
  if tg_op <> 'DELETE' then
    delete from public.media_cleanup where path = new.storage_path;
  end if;
  if tg_op = 'INSERT' and new.request_id is not null then
    insert into public.push_jobs(subscription_id, recipient, kind, entry_id)
    select id, "user", 'entry', new.id from public.push_subscriptions
    where "user" = case lower(new.created_by) when 'nathan' then 'luisa' when 'luisa' then 'nathan' end;
  end if;
  return null;
end $$;
create trigger journal_changed after insert or update or delete on public.journal_entry
  for each row execute function public.luxna_journal_changed();

create function public.luxna_chat_added() returns trigger
language plpgsql set search_path = '' as $$
begin
  insert into public.push_jobs(subscription_id,recipient,kind,entry_id,chat_id)
  select id,"user",new.kind,new.entry_id,new.id from public.push_subscriptions
  where "user" = new.recipient;
  return null;
end $$;
create trigger chat_added after insert on public.chat_messages
  for each row when (new.request_id is not null) execute function public.luxna_chat_added();

create function public.luxna_claim_push() returns setof public.push_jobs
language plpgsql set search_path = '' as $$
begin
  delete from public.push_jobs where expires_at <= now();
  return query
    update public.push_jobs set available_at = now() + interval '2 minutes',
      attempts = attempts + 1, lease = gen_random_uuid()
    where id in (
      select id from public.push_jobs
      where available_at <= now() and attempts < 5
      order by available_at, id limit 1 for update skip locked
    ) returning *;
end $$;

-- Use a bound text parameter rather than constructing a PostgREST OR expression.
create function public.luxna_search(term text) returns setof public.journal_entry
language sql stable set search_path = '' as $$
  select * from public.journal_entry
  where term = '' or strpos(lower(title),lower(term)) > 0
    or strpos(lower(text),lower(term)) > 0
$$;

revoke execute on function public.luxna_journal_changed(), public.luxna_chat_added(),
 public.luxna_claim_push(), public.luxna_search(text) from public,anon,authenticated;
grant execute on function public.luxna_claim_push(), public.luxna_search(text) to service_role;
notify pgrst, 'reload schema';
commit;
