-- Read-only. Expect zero for each mismatch. Review unlinked objects separately.
select
  (select count(*) from public.journal_entry where
    date !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' or not pg_input_is_valid(date,'date')) as invalid_dates,
  (select count(*) from public.journal_entry where lower(created_by) not in ('nathan','luisa')) as unknown_creator,
  (select count(*) from public.journal_entry where image_url is not null and storage_path is null) as no_path,
  (select count(*) from public.chat_messages m where entry_id is not null and not exists
    (select 1 from public.journal_entry j where j.id=m.entry_id)) as dangling_messages,
  (select count(*) from public.push_subscriptions where endpoint is null
    or endpoint is distinct from subscription_data->>'endpoint') as invalid_endpoints;
-- Replace images if SUPABASE_BUCKET differs. Verify the actual configured bucket separately.
select
  (select count(*) from public.journal_entry j where storage_path is not null and not exists
    (select 1 from storage.objects o where bucket_id='images' and o.name=j.storage_path)) as missing_objects,
  (select count(*) from storage.objects o where bucket_id='images' and not exists
    (select 1 from public.journal_entry j where j.storage_path=o.name)) as unlinked_objects;
