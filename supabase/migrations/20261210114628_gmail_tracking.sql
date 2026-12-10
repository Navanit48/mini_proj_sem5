-- Additive Gmail integration. Only the backend may inspect credentials or call these RPCs.
create table public.gmail_oauth_states (
  user_id uuid primary key references auth.users on delete cascade,
  state_hash text unique not null,
  binding_hash text not null,
  verifier text not null,
  code_cipher text,
  expires_at timestamptz not null
);
create table public.gmail_connections (
  id uuid primary key default gen_random_uuid(),
  user_id uuid unique not null references auth.users on delete cascade,
  email text unique not null,
  credential text not null,
  health text not null default 'pending',
  last_success timestamptz,
  cursor_at timestamptz,
  history_id text,
  rules_hash text,
  failures integer not null default 0,
  next_run timestamptz not null default now(),
  lease uuid,
  lease_until timestamptz
);
create index gmail_due on public.gmail_connections(next_run) where health <> 'reconnect';
create table public.gmail_messages (
  id uuid primary key default gen_random_uuid(),
  connection_id uuid not null references public.gmail_connections on delete cascade,
  message_id text not null,
  disposition text not null,
  recorded_at timestamptz not null default now(),
  finding jsonb not null,
  application_id uuid references public.applications on delete set null,
  unique(connection_id,message_id)
);
create index gmail_review on public.gmail_messages(connection_id,disposition);
alter table public.gmail_connections enable row level security;
alter table public.gmail_oauth_states enable row level security;
alter table public.gmail_messages enable row level security;
revoke all on public.gmail_connections, public.gmail_oauth_states, public.gmail_messages from public,anon,authenticated;
grant select,insert,update,delete on public.gmail_connections, public.gmail_oauth_states, public.gmail_messages to service_role;

alter table public.application_events drop constraint application_events_source_check,
  add constraint application_events_source_check check(source in ('aidflow','user','n8n','gmail','gmail_sandbox')),
  add column gmail_details jsonb;
alter table public.applications add column tracking_only boolean not null default false;
alter table public.checklists add column gmail_created boolean not null default false;
alter table public.checklist_items add column gmail_event_id uuid references public.application_events on delete cascade;
create index checklist_items_gmail_event on public.checklist_items(gmail_event_id) where gmail_event_id is not null;
create index applications_owner_ref on public.applications(user_id,upper(acknowledgement_number))
  where acknowledgement_number is not null;

create function public.gmail_connect(p_owner uuid,p_state text,p_email text,p_credential text)
returns boolean language plpgsql set search_path='' as $$
begin
  delete from public.gmail_oauth_states where user_id=p_owner and state_hash=p_state
    and code_cipher is not null and expires_at>now();
  if not found then return false; end if;
  insert into public.gmail_connections(user_id,email,credential)
    values(p_owner,lower(p_email),p_credential)
    on conflict(user_id) do update set credential=excluded.credential,health='pending',
      next_run=now(),lease=null,lease_until=null,failures=0
    where gmail_connections.email=excluded.email;
  return found;
end $$;

create function public.gmail_claim(p_lease uuid,p_owner uuid default null)
returns setof public.gmail_connections language sql set search_path='' as $$
  update public.gmail_connections set lease=p_lease,lease_until=now()+interval '120 seconds'
  where id=(
    select id from public.gmail_connections where health<>'reconnect' and next_run<=now()
    and (p_owner is null or user_id=p_owner) and (lease_until is null or lease_until<now())
    order by next_run limit 1 for update skip locked
  ) returning *
$$;

create function public.gmail_link(p_owner uuid,p_application uuid,p_reference text)
returns boolean language plpgsql set search_path='' as $$
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text,0));
  if exists(select from public.applications where user_id=p_owner
    and upper(acknowledgement_number)=p_reference and id<>p_application) then return false; end if;
  update public.applications set acknowledgement_number=p_reference
    where user_id=p_owner and id=p_application and
    (acknowledgement_number is null or upper(acknowledgement_number)=p_reference);
  return found;
end $$;

-- Run matching, the existing status RPC, receipt, provenance and tasks in one transaction.
-- A confirmed suggestion takes its saved, verified evidence exclusively from the database.
create function public.gmail_ingest(p_connection uuid,p_owner uuid,p_lease uuid,p_finding jsonb,
  p_progress integer,p_title text,p_review uuid default null,p_application uuid default null,
  p_create boolean default false)
returns text language plpgsql set search_path='' as $$
declare
  conn public.gmail_connections%rowtype;
  msg public.gmail_messages%rowtype;
  app public.applications%rowtype;
  candidate_ids uuid[];
  scheme uuid;
  ref text;
  s text;
  src text;
  event_key text;
  t timestamptz;
  outcome text;
  descr text;
  details jsonb;
  checklist uuid;
  repeat_evidence boolean;
begin
  select * into strict conn from public.gmail_connections where id=p_connection and user_id=p_owner for update;
  if p_review is null or p_lease is not null then
    if conn.lease is distinct from p_lease or p_lease is null or conn.lease_until<=now()
      then return 'lease_lost'; end if;
  end if;
  if p_review is null then
    insert into public.gmail_messages(connection_id,message_id,disposition,finding)
      values(conn.id,p_finding->>'message_id','review',p_finding)
      on conflict(connection_id,message_id) do nothing returning * into msg;
    if not found then return 'duplicate'; end if;
  else
    select * into strict msg from public.gmail_messages where id=p_review and connection_id=conn.id for update;
    if msg.disposition<>'suggestion' and not (p_lease is not null and msg.disposition='unmatched')
      then return 'unavailable'; end if;
    p_finding:=msg.finding;
  end if;
  if p_finding->>'classification'<>'candidate' or p_finding->>'verification' not in ('verified','sandbox')
    then return 'review'; end if;
  select id into strict scheme from public.schemes where slug=p_finding->>'scheme';
  ref:=p_finding->>'reference';
  s:=p_finding->>'status';
  t:=(p_finding->>'occurred_at')::timestamptz;
  src:=case when p_finding->>'verification'='sandbox' then 'gmail_sandbox' else 'gmail' end;
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text,0));
  select array_agg(id) into candidate_ids from public.applications where user_id=p_owner
    and upper(acknowledgement_number)=ref and scheme_id=scheme;
  if p_review is null or p_lease is not null then
    if cardinality(candidate_ids)=1 then p_application:=candidate_ids[1];
    else
      outcome:=case when s='submitted_to_government' or cardinality(candidate_ids)>1 then 'suggestion' else 'unmatched' end;
      update public.gmail_messages set disposition=outcome where id=msg.id;
      return outcome;
    end if;
  elsif p_create then
    if candidate_ids is not null or s<>'submitted_to_government' then return 'conflict'; end if;
    insert into public.applications(user_id,scheme_id,application_code,status,tracking_only,acknowledgement_number)
      values(p_owner,scheme,'EXT-'||gen_random_uuid()::text,'ready_for_government_submission',true,ref)
      returning id into p_application;
  end if;
  select * into app from public.applications where id=p_application and user_id=p_owner and scheme_id=scheme for update;
  if not found or (app.acknowledgement_number is not null and upper(app.acknowledgement_number)<>ref)
     or (candidate_ids is not null and not (app.id=any(candidate_ids))) then return 'conflict'; end if;
  if app.status not in ('ready_for_government_submission','submitted_to_government','under_government_review',
     'query_raised','approved','rejected') or (app.status in ('approved','rejected') and app.status<>s)
     or (s='submitted_to_government' and app.status not in ('ready_for_government_submission','submitted_to_government'))
     or t<app.external_status_updated_at or (t=app.external_status_updated_at and s<>app.status)
     then
       update public.gmail_messages set disposition='review' where id=msg.id;
       return 'review';
  end if;
  event_key:='gmail:'||encode(sha256(convert_to(conn.email||':'||msg.message_id,'UTF8')),'hex');
  if exists(select from public.application_events where application_id=app.id and external_event_key=event_key) then
    update public.gmail_messages set disposition='duplicate',finding='{}' where id=msg.id;
    return 'duplicate';
  end if;
  details:=p_finding-'classification';
  descr:=case when src='gmail_sandbox' then 'Sandbox demonstration' else 'Gmail notification' end
     ||' · '||(p_finding->>'evidence');
  descr:=concat_ws(' · ',descr,p_finding->>'action','Rejection reason: '||(p_finding->>'reason'),
    'Deadline '||(p_finding->>'deadline'));
  outcome:=public.record_external_event(app.id,p_owner,app.status,s,ref,descr,p_title,p_progress,src,t,event_key);
  if outcome='conflict' then return 'review'; end if;
  if outcome='duplicate' then
    select exists(select from public.application_events where application_id=app.id and source=src and status=s
      and id=(select id from public.application_events where application_id=app.id and source<>'aidflow' order by occurred_at desc limit 1) and
      (gmail_details-array['message_id','received_at','occurred_at'])=(details-array['message_id','received_at','occurred_at']))
      into repeat_evidence;
    if not repeat_evidence then
      insert into public.application_events(application_id,status,description,progress,source,occurred_at,external_event_key)
        values(app.id,s,descr,p_progress,src,t,event_key);
      insert into public.notifications(user_id,type,title,message,metadata,is_read)
        values(p_owner,'status_update',p_title,descr,jsonb_build_object('source',src,'application_id',app.id),false);
      outcome:='changed';
    end if;
    update public.applications set external_status_updated_at=t,updated_at=now() where id=app.id;
  end if;
  if outcome='changed' then
    update public.application_events set gmail_details=details where application_id=app.id and external_event_key=event_key;
    if p_finding->>'action' is not null then
      select id into checklist from public.checklists where user_id=p_owner and scheme_id=scheme
        order by (status='active') desc,created_at desc limit 1 for update;
      if checklist is null then
        insert into public.checklists(user_id,scheme_id,gmail_created) values(p_owner,scheme,true) returning id into checklist;
      else
        update public.checklists set status='active' where id=checklist and status='completed';
      end if;
      insert into public.checklist_items(checklist_id,title,description,due_date,gmail_event_id)
        values(checklist,case when src='gmail_sandbox' then 'Sandbox email request' else 'Application email request' end,
          descr,(p_finding->>'deadline')::date,(select id from public.application_events
          where application_id=app.id and external_event_key=event_key));
    end if;
  end if;
  update public.gmail_messages set application_id=app.id,disposition=outcome,finding='{}' where id=msg.id;
  return outcome;
end $$;
revoke all on function public.gmail_connect(uuid,text,text,text),public.gmail_claim(uuid,uuid),
  public.gmail_link(uuid,uuid,text),public.gmail_ingest(uuid,uuid,uuid,jsonb,integer,text,uuid,uuid,boolean)
  from public,anon,authenticated;
grant execute on function public.gmail_connect(uuid,text,text,text),public.gmail_claim(uuid,uuid),
  public.gmail_link(uuid,uuid,text),public.gmail_ingest(uuid,uuid,uuid,jsonb,integer,text,uuid,uuid,boolean)
  to service_role;


-- Reconsider a stored communication only after an exact owned reference exists.
create function public.gmail_pending(p_connection uuid,p_lease uuid)
returns setof public.gmail_messages language sql set search_path='' as $$
  select m.* from public.gmail_connections c join public.gmail_messages m on m.connection_id=c.id
  where c.id=p_connection and c.lease=p_lease and c.lease_until>now()
  and m.disposition in ('unmatched','suggestion')
  and 1=(select count(*) from public.applications a join public.schemes s on s.id=a.scheme_id
         where a.user_id=c.user_id and upper(a.acknowledgement_number)=m.finding->>'reference'
         and s.slug=m.finding->>'scheme')
  order by (m.finding->>'occurred_at')::timestamptz limit 50
$$;
revoke all on function public.gmail_pending(uuid,uuid) from public,anon,authenticated;
grant execute on function public.gmail_pending(uuid,uuid) to service_role;

-- Explicit owner-requested deletion after disconnect. Rebuild the existing status
-- projection from surviving package/manual/webhook events in the same transaction.
create function public.gmail_forget(p_owner uuid) returns boolean language plpgsql set search_path='' as $$
declare
  app public.applications%rowtype;
  latest public.application_events%rowtype;
  affected uuid[];
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text,0));
  if exists(select from public.gmail_connections where user_id=p_owner) then return false; end if;
  select array_agg(distinct i.checklist_id) into affected from public.checklist_items i
    join public.checklists c on c.id=i.checklist_id where c.user_id=p_owner and i.gmail_event_id is not null;
  for app in select * from public.applications a where a.user_id=p_owner and
    exists(select from public.application_events e where e.application_id=a.id and e.source in ('gmail','gmail_sandbox'))
    for update loop
    delete from public.application_events where application_id=app.id and source in ('gmail','gmail_sandbox');
    select * into latest from public.application_events where application_id=app.id order by occurred_at desc,progress desc limit 1;
    if not found and app.tracking_only then
      delete from public.applications where id=app.id;
    else
      update public.applications set status=coalesce(latest.status,'ready_for_government_submission'),
        external_status_updated_at=case when latest.source in ('user','n8n') then latest.occurred_at end,
        external_submitted_at=(select max(occurred_at) from public.application_events where application_id=app.id
          and status='submitted_to_government'),updated_at=now() where id=app.id;
    end if;
  end loop;
  delete from public.checklists c where c.id=any(affected) and c.gmail_created and
    not exists(select from public.checklist_items i where i.checklist_id=c.id);
  update public.checklists c set status='completed' where c.id=any(affected)
    and exists(select from public.checklist_items i where i.checklist_id=c.id)
    and not exists(select from public.checklist_items i where i.checklist_id=c.id and not i.is_completed);
  delete from public.notifications where user_id=p_owner and metadata->>'source' in ('gmail','gmail_sandbox');
  return true;
end $$;
revoke all on function public.gmail_forget(uuid) from public,anon,authenticated;
grant execute on function public.gmail_forget(uuid) to service_role;
