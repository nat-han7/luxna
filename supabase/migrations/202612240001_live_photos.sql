-- Additive. Existing entries remain stills and the previous app can keep reading.
begin;
set local lock_timeout = '5s';
alter table public.journal_entry add column motion_path text
  check (motion_path is null or
    (storage_path is not null and motion_path ~ '^[0-9a-f]{32}[.]mp4$'));

-- Mirror photo staging without changing the existing notification trigger.
create function public.luxna_motion_changed() returns trigger
language plpgsql set search_path = '' as $$
begin
  if tg_op in ('UPDATE','DELETE') and old.motion_path is not null and
     (tg_op = 'DELETE' or old.motion_path is distinct from new.motion_path) then
    insert into public.media_cleanup(path) values(old.motion_path)
      on conflict(path) do update set available_at = excluded.available_at;
  end if;
  if tg_op <> 'DELETE' and new.motion_path is not null then
    delete from public.media_cleanup where path = new.motion_path;
  end if;
  return null;
end $$;
revoke execute on function public.luxna_motion_changed() from public, anon, authenticated;
create trigger motion_changed after insert or update or delete on public.journal_entry
  for each row execute function public.luxna_motion_changed();
notify pgrst, 'reload schema';
commit;
