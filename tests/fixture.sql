-- Synthetic legacy rows only. Confirm that the migration preserves all of them.
insert into journal_entry(title,text,date,storage_path,image_url)
values ('Legacy','Original','2024-02-29','legacy.jpg','https://invalid.invalid/legacy.jpg');
insert into chat_messages(sender,recipient,message,kind,entry_id)
select 'luisa','nathan','Legacy','reminder',id from journal_entry;
insert into push_subscriptions("user",endpoint,subscription_data)
values ('luisa','https://example.invalid/fixture','{"endpoint":"https://example.invalid/fixture"}');
insert into app_settings values ('maintenance_mode','false');
