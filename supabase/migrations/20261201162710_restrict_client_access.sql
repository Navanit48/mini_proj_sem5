CREATE TABLE IF NOT EXISTS public.notifications (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  type TEXT DEFAULT 'info' CHECK (type IN ('reminder', 'status_update', 'info')),
  title TEXT NOT NULL,
  message TEXT NOT NULL,
  metadata JSONB DEFAULT '{}'::jsonb,
  is_read BOOLEAN DEFAULT FALSE,
  sent_at TIMESTAMPTZ DEFAULT NOW()
);
alter table public.notifications enable row level security;
create index if not exists idx_notifications_user_id on public.notifications(user_id);
drop policy if exists notifications_owner_read on public.notifications;
create policy notifications_owner_read on public.notifications for select to authenticated
using (user_id = (select auth.uid()));

-- FastAPI owns mutations and verifies the caller before using service_role.
drop policy if exists schemes_service_all on public.schemes;
drop policy if exists profiles_service on public.user_profiles;
drop policy if exists checklists_service on public.checklists;
drop policy if exists items_service on public.checklist_items;
drop policy if exists items_read on public.checklist_items;
drop policy if exists notifications_service on public.notifications;
drop policy if exists checklist_items_read_owned on public.checklist_items;
create policy checklist_items_read_owned on public.checklist_items for select to authenticated
using (exists (select 1 from public.checklists c where c.id = checklist_id and c.user_id = (select auth.uid())));

-- Prevent direct client mutations of roles, verification evidence and storage paths.
revoke all privileges on public.user_profiles, public.documents, public.checklists,
  public.checklist_items, public.notifications from public, anon, authenticated;
grant select on public.user_profiles, public.documents, public.checklists,
  public.checklist_items, public.notifications to authenticated;
grant select, insert, update, delete on public.user_profiles, public.documents,
  public.checklists, public.checklist_items, public.notifications to service_role;
drop policy if exists documents_bucket_owner_insert on storage.objects;
drop policy if exists documents_bucket_owner_update on storage.objects;
drop policy if exists documents_bucket_owner_delete on storage.objects;
drop policy if exists service_storage on storage.objects;
drop policy if exists docs_upload on storage.objects;
drop policy if exists docs_delete on storage.objects;

-- One transaction for the state, timeline and notification. Only the API may call it.
alter table public.application_events add column if not exists external_event_key text;
create unique index if not exists application_events_external_key
  on public.application_events(application_id, external_event_key)
  where external_event_key is not null;

create or replace function public.record_external_event(
  p_id uuid, p_owner uuid, p_expected text, p_status text, p_ack text,
  p_description text, p_title text, p_progress integer, p_source text,
  p_time timestamptz, p_key text
) returns text language plpgsql security invoker set search_path = '' as $$
declare
  app public.applications%rowtype;
  event_time timestamptz := coalesce(p_time, now());
begin
  select * into strict app from public.applications where id=p_id and user_id=p_owner for update;
  if p_key is not null and exists (select 1 from public.application_events where
        application_id=p_id and external_event_key=p_key) then return 'duplicate'; end if;
  if app.status <> p_expected or event_time < app.external_status_updated_at then return 'conflict'; end if;
  if app.status = p_status then
    if p_ack is not null and p_ack is distinct from app.acknowledgement_number then
      update public.applications set acknowledgement_number=p_ack, updated_at=now() where id=p_id;
    end if;
    return 'duplicate';
  end if;
  update public.applications set status=p_status, acknowledgement_number=coalesce(p_ack,acknowledgement_number),
    external_status_updated_at=event_time, updated_at=now(),
    external_submitted_at=case when p_status='submitted_to_government' then event_time else external_submitted_at end
    where id=p_id;
  insert into public.application_events(application_id,status,description,progress,source,occurred_at,external_event_key)
    values(p_id,p_status,p_description,p_progress,p_source,event_time,p_key);
  insert into public.notifications(user_id,type,title,message,metadata,is_read)
    values(p_owner,'status_update',p_title,app.application_code || ': ' || p_description,
           jsonb_build_object('application_id',p_id,'status',p_status,'source',p_source),false);
  return 'changed';
end;
$$;
revoke all on function public.record_external_event(uuid,uuid,text,text,text,text,text,integer,text,timestamptz,text) from public, anon, authenticated;
grant execute on function public.record_external_event(uuid,uuid,text,text,text,text,text,integer,text,timestamptz,text) to service_role;
