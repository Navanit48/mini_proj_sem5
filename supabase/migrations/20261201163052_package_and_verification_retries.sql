update storage.buckets
set allowed_mime_types = array_append(allowed_mime_types,'image/png')
where id='documents' and not ('image/png'=any(allowed_mime_types));

alter table public.documents add column if not exists verification_started_at timestamptz;
-- Preserve legacy OCR data and provide absent fields on both fresh and older installations.
alter table public.documents add column if not exists validation_summary text,
  add column if not exists warnings jsonb default '[]',
  add column if not exists mismatches jsonb default '[]';

create or replace function public.save_aidflow_package(p_id uuid, p_owner uuid, p_scheme uuid,
    p_check uuid, p_code text, p_profile jsonb, p_eligibility jsonb, p_documents jsonb)
returns uuid language plpgsql security invoker set search_path='' as $$
declare existing public.applications%rowtype;
begin
  insert into public.applications(id,user_id,scheme_id,eligibility_check_id,application_code,
      profile_snapshot,eligibility_snapshot,status)
  values(p_id,p_owner,p_scheme,p_check,p_code,p_profile,p_eligibility,'submitted')
  on conflict(id) do nothing;
  if not found then
    select * into strict existing from public.applications where id=p_id and user_id=p_owner;
    if existing.scheme_id<>p_scheme or existing.profile_snapshot<>p_profile
       or existing.eligibility_check_id is distinct from p_check
       or (select coalesce(array_agg(d.document_snapshot->>'id' order by d.document_snapshot->>'id'),array[]::text[])
           from public.application_documents d where d.application_id=p_id)
          <> (select coalesce(array_agg(value->>'id' order by value->>'id'),array[]::text[]) from jsonb_array_elements(p_documents)) then
      raise exception 'Submission key already used for another package' using errcode='23505';
    end if;
    return p_id;
  end if;
  insert into public.application_documents(application_id,document_id,document_snapshot)
    select p_id,(value->>'id')::uuid,value from jsonb_array_elements(p_documents);
  insert into public.application_events(application_id,status,description,progress)
    values(p_id,'submitted','Your application package was saved in AidFlow for tracking.',10);
  return p_id;
end;
$$;
revoke all on function public.save_aidflow_package(uuid,uuid,uuid,uuid,text,jsonb,jsonb,jsonb) from public,anon,authenticated;
grant execute on function public.save_aidflow_package(uuid,uuid,uuid,uuid,text,jsonb,jsonb,jsonb) to service_role;
