// Standalone integration test using disposable WASM PostgreSQL and all repository migrations.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const pkg = process.env.PGLITE_MODULE || '@electric-sql/pglite';
const { PGlite } = require(pkg);
const extension = require(path.isAbsolute(pkg) ? path.join(pkg, 'dist/contrib/uuid_ossp.cjs') : pkg + '/contrib/uuid_ossp');
const db = new PGlite({extensions: { 'uuid-ossp': extension.uuid_ossp }});
const query = async (sql, params = []) => (await db.query(sql, params)).rows;
const scalar = async (sql, params = []) => Object.values((await query(sql, params))[0])[0];
async function run() {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth; create schema storage; create table auth.users(id uuid primary key);
    create function auth.uid() returns uuid language sql as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);
    create table storage.objects(id uuid,bucket_id text,name text);
    create function storage.foldername(text) returns text[] language sql as 'select string_to_array($1,chr(47))';
  `);
  const migrations = path.join(__dirname, '../../supabase/migrations');
  for (const file of fs.readdirSync(migrations).filter(f => f.endsWith('.sql')).sort()) {
    try { await db.exec(fs.readFileSync(path.join(migrations, file),'utf8')); }
    catch (err) { throw Error(file + ' · ' + err.message); }
  }
  const [a,b,lease,other,app,outsider] = Array.from({length:6}, () => randomUUID());
  const scheme = 'ayushman-bharat-pmjay';
  const sid = await scalar('select id from schemes where slug=$1',[scheme]);
  await query('insert into auth.users values ($1),($2)',[a,b]);
  // Model the Storage and Auth roles supplied by Supabase, without any real accounts.
  await db.exec(`alter table storage.objects enable row level security;
    grant usage on schema auth, storage to authenticated;
    grant select on storage.objects to authenticated;`);
  assert.equal(await scalar("select public from storage.buckets where id='documents'"), false);
  for (const owner of [a, b]) {
    await query("insert into user_profiles(user_id) values ($1)", [owner]);
    const object = owner + '/sample.png';
    const doc = await scalar(`insert into documents(user_id,file_name,file_type,storage_path)
      values ($1,'sample.png','image/png',$2) returning id`, [owner, object]);
    await query("insert into ocr_results(document_id) values ($1)", [doc]);
    await query("insert into storage.objects(id,bucket_id,name) values ($1,'documents',$2)", [doc, object]);
  }
  for (const owner of [a, b]) {
    await query("select set_config('request.jwt.claim.sub',$1,false)", [owner]);
    await db.exec("set role authenticated");
    assert.deepEqual(await query("select user_id from user_profiles"), [{user_id:owner}]);
    assert.deepEqual(await query("select user_id from documents"), [{user_id:owner}]);
    assert.deepEqual(await query("select document_id as id from ocr_results"), await query("select id from documents"));
    assert.deepEqual(await query("select name from storage.objects"), [{name:owner + '/sample.png'}]);
    for (const table of ['user_profiles','documents']) {
      assert.equal(await scalar("select has_table_privilege(current_user,$1,'insert,update,delete')",[table]),false);
    }
    await db.exec("reset role");
  }
  await db.exec('set role service_role');
  await query("insert into gmail_oauth_states values ($1,'state','binding','verifier','cipher',now()+interval '1 minute')",[a]);
  assert.equal(await scalar("select gmail_connect($1,'state','test@example.invalid','sealed')",[b]),false);
  assert.equal(await scalar("select gmail_connect($1,'state','test@example.invalid','sealed')",[a]),true);
  assert.equal(await scalar("select gmail_connect($1,'state','test@example.invalid','sealed')",[a]),false);
  const conn = (await query('select * from gmail_claim($1,$2)',[lease,a]))[0].id;
  assert.deepEqual(await query('select * from gmail_claim($1,$2)',[other,a]),[]);
  for (const [id, user] of [[app,a],[outsider,b]]) {
    await query("insert into applications(id,user_id,scheme_id,application_code,status) values($1,$2,$3,$4,'ready_for_government_submission')",[id,user,sid,id]);
    assert.equal(await scalar("select gmail_link($1,$2,'DEMO-1234')",[user,id]),true);
  }
  assert.equal(await scalar("select gmail_link($1,$2,'DEMO-5678')",[b,app]),false);
  const finding = {message_id:'1',scheme,reference:'DEMO-1234',classification:'candidate',verification:'sandbox',
    status:'query_raised',occurred_at:'2025-10-10T12:00:00Z',received_at:'2025-10-10T12:00:00Z',
    evidence:'Documents required',action:'Document required: Income certificate',deadline:'2025-10-20'};
  const ingest = (overrides={}, lock=lease, review=null, select=null, create=false) =>
    scalar("select gmail_ingest($1,$2,$3,$4,90,'Sandbox update',$5,$6,$7)",[conn,a,lock,{...finding,...overrides},review,select,create]);
  assert.equal(await ingest({},other),'lease_lost');
  assert.equal(await ingest(),'changed');
  assert.equal(await ingest(),'duplicate');
  assert.equal(await ingest({message_id:'2',occurred_at:'2025-10-11T12:00:00Z'}),'duplicate');
  assert.equal(await ingest({message_id:'3',occurred_at:'2025-10-12T12:00:00Z'}),'duplicate');
  assert.equal(await ingest({message_id:'4',status:'approved',occurred_at:'2025-10-11T00:00:00Z'}),'review');
  assert.equal(await scalar('select count(*)::int from application_events'),1);
  assert.equal(await scalar('select count(*)::int from notifications'),1);
  assert.equal(await scalar('select count(*)::int from checklist_items'),1);
  assert.equal(await scalar('select status from applications where id=$1',[outsider]),'ready_for_government_submission');
  assert.equal(await ingest({message_id:'5',classification:'review'}),'review');
  const receipt = {message_id:'6',reference:'DEMO-4321',status:'submitted_to_government',action:null,deadline:null};
  assert.equal(await ingest(receipt),'suggestion');
  const review = await scalar("select id from gmail_messages where message_id='6'");
  assert.equal(await ingest(receipt,null,review,outsider),'conflict');
  assert.equal(await ingest(receipt,null,review,null,true),'changed');
  assert.equal(await scalar('select count(*)::int from applications where tracking_only'),1);
  assert.equal(await scalar("select count(*)::int from application_events where source='gmail_sandbox' and gmail_details is not null"),2);
  for (const role of ['anon','authenticated']) {
    for (const table of ['gmail_connections','gmail_messages','gmail_oauth_states']) {
      assert.equal(await scalar("select has_table_privilege($1,$2,'select')",[role,table]),false);
    }
    assert.equal(await scalar("select has_function_privilege($1,'gmail_claim(uuid,uuid)','execute')",[role]),false);
  }
  const unknown = {message_id:'7',reference:'DEMO-9876',status:'under_government_review',action:null,deadline:null};
  assert.equal(await ingest(unknown),'unmatched');
  const late = randomUUID();
  await query("insert into applications(id,user_id,scheme_id,application_code,status) values($1,$2,$3,$4,'ready_for_government_submission')",[late,a,sid,late]);
  assert.equal(await scalar("select gmail_link($1,$2,'DEMO-9876')",[a,late]),true);
  const pending = await query('select * from gmail_pending($1,$2)',[conn,lease]);
  assert.equal(pending.length,1);
  assert.equal(await ingest(unknown,lease,pending[0].id),'changed');
  await query("insert into applications(user_id,scheme_id,application_code,status,acknowledgement_number) values($1,$2,$3,'ready_for_government_submission','DEMO-9876')",[a,sid,randomUUID()]);
  assert.equal(await ingest({...unknown,message_id:'8'}),'suggestion');
  assert.equal(await scalar('select gmail_forget($1)',[a]),false);
  // An unexpected notification failure must roll back the message receipt and status change.
  await db.exec("reset role");
  await db.exec("alter table notifications add constraint test_rollback check (metadata->>'status'<>'approved') not valid");
  await db.exec("set role service_role");
  await assert.rejects(ingest({message_id:'rollback',status:'approved',occurred_at:'2025-11-01T00:00:00Z'}));
  assert.equal(await scalar("select count(*)::int from gmail_messages where message_id='rollback'"),0);
  assert.equal(await scalar('select status from applications where id=$1',[app]),'query_raised');
  await query('delete from gmail_connections where user_id=$1',[a]);
  assert.equal(await scalar('select count(*)::int from gmail_messages'),0);
  assert.equal(await scalar('select count(*)::int from application_events'),3);
  assert.equal(await scalar('select gmail_forget($1)',[a]),true);
  assert.equal(await scalar('select count(*)::int from checklist_items'),0);
  assert.equal(await scalar('select count(*)::int from application_events'),0);
  assert.equal(await scalar('select count(*)::int from notifications'),0);
  console.log('PASS · ordered migrations, OAuth ownership and replay, lease fencing, references, status transaction, replay, stale events, checklist, notification, suggestions, grants and disconnect');
}
run().catch(e => { console.error(e.message); process.exitCode=1; }).finally(() => db.close());

