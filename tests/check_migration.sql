do $$
begin
  assert (select count(*) from journal_entry where version=1 and title='Legacy' and storage_path='legacy.jpg')=1;
  assert (select count(*) from luxna_search('Legacy') where motion_path is null)=1;
  assert (select count(*) from chat_messages m join journal_entry j on j.id=m.entry_id)=1;
  assert (select count(*) from push_subscriptions)=1;
  assert (select count(*) from app_settings)=1;
  assert (select count(*) from media_cleanup)=0;
  assert (select count(*) from push_jobs)=0;
  assert not has_table_privilege('anon','public.journal_entry','SELECT');
  assert not has_table_privilege('authenticated','public.push_jobs','INSERT');
  assert not has_function_privilege('anon','public.luxna_claim_push()','EXECUTE');
  assert has_function_privilege('service_role','public.luxna_search(text)','EXECUTE');
end $$;
