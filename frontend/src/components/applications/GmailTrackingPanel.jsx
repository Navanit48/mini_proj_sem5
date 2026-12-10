import { useEffect, useRef, useState } from 'react';
import api from '../../lib/api';

const button = 'rounded-lg border border-border px-3 py-2 text-sm font-medium disabled:opacity-50';
const creds = { withCredentials: true };
const healthLabels = {
  no_sources: 'No supported sender configured', pending: 'Awaiting first sync', healthy: 'Healthy', reconnect: 'Authorization expired or revoked',
  rate_limited: 'Google rate limit reached. Retry scheduled.', network: 'Network unavailable. Retry scheduled.',
};
const when = value => value ? new Date(value).toLocaleString('en-IN') : 'No successful sync recorded';
const detail = error => error.response?.data?.detail || 'Gmail tracking is temporarily unavailable.';

function Review({ row, applications, act, busy }) {
  const [choice, setChoice] = useState('');
  const eligible = applications.filter(app => app.scheme_slug === row.scheme &&
    (!app.acknowledgement_number || app.acknowledgement_number.toUpperCase() === row.reference));
  const endpoint = `/gmail/reviews/${row.id}`;
  return <li className="space-y-2 border-t border-border pt-3">
    <p>{row.verification === 'sandbox' && 'Sandbox · '}{row.scheme} · {row.received_at ? new Date(row.received_at).toLocaleString() : 'Receipt time unavailable'}</p>
    <p>{row.disposition === 'suggestion' ? `Confirm where to track ${row.reference}.` : row.disposition === 'unmatched' ? `Unmatched reference ${row.reference}. Link this reference to your application to track it.` : 'Manual review required. Check the original message in Gmail.'} {row.evidence}</p>
    {row.disposition === 'suggestion' && <>
      <select aria-label="Application for detected reference" className={button} value={choice} onChange={e => setChoice(e.target.value)}>
        <option value="">Choose application</option>
        {eligible.map(app => <option key={app.id} value={app.id}>{app.application_code} · {app.scheme_name}</option>)}
        {row.status === 'submitted_to_government' && <option value="new">Create external tracking record</option>}
      </select>{' '}
      <button className={button} disabled={busy || !choice} onClick={() => act(() => api.post(endpoint,
        choice === 'new' ? { create: true } : { application_id: choice }), 'Association saved.')}>Confirm</button>
    </>}
    <button className={button} disabled={busy} onClick={() => act(() => api.delete(endpoint), 'Review details removed.')}>Dismiss</button>
  </li>;
}

export default function GmailTrackingPanel({ application, applications = [] }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [consent, setConsent] = useState(false);
  const [reference, setReference] = useState('');
  const initial = useRef(null);

  useEffect(() => {
    let mounted = true;
    let loading = false;
    async function refresh() {
      if (loading) return;
      loading = true;
      try {
        if (!initial.current) {
          const url = new URL(window.location.href);
          const step = url.searchParams.get('gmail');
          if (step) {
            url.searchParams.delete('gmail');
            window.history.replaceState(window.history.state, '', url);
          }
          initial.current = step === 'finish'
            ? api.post('/gmail/finish', {}, creds).then(() => 'Gmail connected.', detail)
            : Promise.resolve(step === 'denied' ? 'Google authorization was cancelled.' : '');
        }
        const message = await initial.current;
        if (mounted && message) { setNotice(message); initial.current = Promise.resolve(''); }
        const result = await api.get('/gmail');
        if (mounted) { setData(result.data); setError(''); }
      } catch (e) {
        if (mounted) { setError(detail(e)); setData(null); }
      } finally { loading = false; }
    }
    refresh();
    const timer = setInterval(() => { if (!document.hidden) refresh(); }, 15000);
    return () => { mounted = false; clearInterval(timer); };
  }, []);

  async function act(fn, message) {
    setBusy(true); setNotice(''); setError('');
    try {
      const result = await fn();
      if (result?.data?.authorization_url) { window.location.assign(result.data.authorization_url); return; }
      setNotice(result?.data?.disconnected && !result.data.revocation_confirmed
        ? 'Disconnected locally. Remove AidFlow in Google Account permissions to confirm revocation.' : message);
      setData((await api.get('/gmail')).data);
    } catch (e) { setError(detail(e)); }
    finally { setBusy(false); }
  }
  const conn = data?.connection;
  const source = data?.sources.find(s => s.scheme === application?.scheme_slug);
  const updates = (application?.timeline || []).filter(e => ['gmail', 'gmail_sandbox'].includes(e.source));
  return <section className="space-y-3 rounded-2xl border border-border/60 bg-card p-5 sm:p-6">
    <h2 className="font-semibold text-foreground">Gmail application tracking</h2>
    {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {!data && !error && <p>Checking connection…</p>}
    {data && <>
      <div className="space-y-1 text-sm">
        <p>{conn ? conn.email : 'Gmail is not connected.'}</p>
        <p>Automatic tracking {conn && data.automatic && !['reconnect','no_sources'].includes(conn.health) && (data.sandbox_scheme || data.sources.some(s => s.sender) || conn.health === 'healthy') ? `enabled · every ${data.interval_seconds} seconds` : 'disabled'}</p>
        {conn && <><p>Connection health · {healthLabels[conn.health] || 'Synchronization failed. Retry scheduled.'}</p>
          <p>Last successful synchronization · {when(conn.last_success)}</p></>}
        {application && conn?.last_success && !updates.length && <p>No matching email update recorded for this application.</p>}
        {source && <p>{source.channel} <a href={source.portal} target="_blank" rel="noreferrer" className="text-primary underline">Open official scheme site</a></p>}
        {data.sandbox_scheme && <p>Controlled sandbox email enabled for {data.sandbox_scheme}.</p>}
      </div>
      {(!conn || conn.health === 'reconnect') && <>
        <p className="text-sm text-muted-foreground">Google grants read access across your mailbox. AidFlow searches for configured senders and subjects or a linked internship reference in a subject, checks sender authentication, and saves matched status evidence and explicit actions. Email bodies and attachments are not retained or sent to AI providers.</p>
        {data.configured ? <label className="block text-sm"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> I authorize AidFlow to track supported emails in the background.</label>
          : <p className="text-sm text-amber-300">Google OAuth setup is required on this backend.</p>}
        <button className={button} disabled={!data.configured || !consent || busy} onClick={() => act(() => api.post('/gmail/authorize', {}, creds))}>{conn ? 'Reconnect Gmail' : 'Connect Gmail'}</button>
      </>}
      {conn && <div className="space-y-2">
        <button className={button} disabled={busy || conn.health === 'reconnect'} onClick={() => act(() => api.post('/gmail/sync'), 'Sync requested. The last successful sync shows when it finishes.')}>Sync Now</button>{' '}
        <details className="text-sm"><summary className="cursor-pointer">Disconnect Gmail</summary>
          <p className="my-2">Disconnecting removes the token, sync history and pending reviews. Saved timeline events, notifications and checklist items remain in your AidFlow account.</p>
          <button className={button} disabled={busy} onClick={() => act(() => api.delete('/gmail', creds), 'Gmail disconnected and access revoked.')}>Confirm disconnect</button>
        </details>
      </div>}
      {!conn && data.configured && <details className="text-sm"><summary className="cursor-pointer">Delete saved Gmail tracking history</summary>
        <p className="my-2">Remove Gmail timeline events, notifications and email checklist items. Each package returns to its latest remaining status. External records with only Gmail events are deleted.</p>
        <button className={button} disabled={busy} onClick={() => act(() => api.delete('/gmail/history'), 'Gmail tracking history deleted.')}>Confirm deletion</button>
      </details>}
      {application && !application.acknowledgement_number && <form className="flex flex-wrap items-end gap-2" onSubmit={e => {
        e.preventDefault(); act(() => api.put(`/gmail/references/${application.id}`, { reference }), 'Reference linked.');
      }}>
        <label className="text-sm">Official application reference<input className="block rounded-lg border border-border bg-secondary p-2" required minLength={4} maxLength={40} value={reference} onChange={e => setReference(e.target.value)} /></label>
        <button className={button} disabled={busy}>Link reference</button>
      </form>}
      {!application && data.reviews.length > 0 && <div><h3 className="font-medium">Messages requiring review</h3>
        <ul className="mt-2 space-y-3 text-sm">{data.reviews.map(row => <Review key={row.id} row={row} applications={applications} act={act} busy={busy} />)}</ul></div>}
      {application && data.reviews.length > 0 && <a className="text-sm text-primary underline" href="/applications">Review unmatched messages</a>}
      <details className="text-sm"><summary className="cursor-pointer">Scheme communication sources</summary>
        <ul className="mt-2 space-y-2">{data.sources.map(s => <li key={s.scheme}><a href={s.portal} target="_blank" rel="noreferrer" className="text-primary underline">{s.scheme}</a> · {s.channel} {s.sender}</li>)}</ul>
      </details>
    </>}
  </section>;
}

