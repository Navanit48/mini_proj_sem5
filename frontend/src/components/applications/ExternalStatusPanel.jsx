import { SOURCE_LABELS } from './ApplicationTimeline';
import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import api from '../../lib/api';
import { EXTERNAL_OPTIONS, STATUS_LABELS, canRecordExternalStatus } from '../../lib/applicationStatus';

const fieldClasses = 'w-full rounded-xl border border-border bg-secondary/40 px-3 py-2.5 text-sm text-foreground';

/**
 * Lets the person record what the official channel says. AidFlow never contacts the
 * government; this is the manual path next to the n8n email workflow.
 */
const ExternalStatusPanel = ({ application, onUpdated }) => {
  const [status, setStatus] = useState('');
  const [acknowledgement, setAcknowledgement] = useState('');
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const latest = [...(application.timeline || [])].reverse().find(event => Object.hasOwn(SOURCE_LABELS, event.source));
  const sandbox = application.acknowledgement_number === `DEMO-${application.application_code}`;
  const needsReceipt = application.status === 'ready_for_government_submission' && !application.acknowledgement_number;
  const canEdit = canRecordExternalStatus(application.status);

  const options = EXTERNAL_OPTIONS.map(([value, label]) => [
    value, value === application.status ? `${label} (update acknowledgement number)` : label,
  ]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (needsReceipt ? !acknowledgement.trim() : !status) return;
    setSaving(true);
    setError('');
    try {
      const { data } = await api.post(`/applications/${application.id}/external-status`, {
        status: needsReceipt ? 'submitted_to_government' : status,
        acknowledgement_number: acknowledgement.trim() || null,
        note: note.trim() || null,
      });
      setStatus('');
      setNote('');
      setAcknowledgement('');
      onUpdated(data);
    } catch (requestError) {
      setError(requestError.response?.data?.detail || 'The status could not be saved. Please try again.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="rounded-2xl border border-border/60 bg-card p-5 sm:p-6" aria-labelledby="update-status-heading">
      <h2 id="update-status-heading" className="font-semibold text-foreground">Department updates</h2>
      <div aria-live="polite" className="mt-2 text-sm">
        {latest ? (
          <p>{STATUS_LABELS[latest.status] || latest.status} · {latest.source === 'n8n' && sandbox ? 'Sandbox demonstration via webhook' : SOURCE_LABELS[latest.source]}
            {latest.received_at && <> · Received {new Date(latest.received_at).toLocaleString('en-IN')}</>}
            {latest.occurred_at && <> · {new Date(latest.occurred_at).toLocaleString('en-IN')}</>}
          </p>
        ) : <p>Awaiting first external update.</p>}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        {sandbox ? 'This package uses a synthetic demonstration reference.'
          : 'Matched communications appear here after processing. Use the official portal for the department’s current record.'}
      </p>
      {canEdit && <details key={needsReceipt ? 'receipt' : 'manual'} className="mt-4">
        <summary className="cursor-pointer text-sm font-medium">{needsReceipt ? 'Manual fallback · link your submission receipt' : 'Manual fallback · record a portal update'}</summary>
        {needsReceipt && <p className="mt-2 text-xs text-muted-foreground">After submitting on the official portal, enter the reference from your receipt.</p>}
      <form onSubmit={handleSubmit} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        {!needsReceipt && <label className="space-y-1.5 text-xs font-medium text-muted-foreground sm:col-span-2">
          <span>What does the official channel show?</span>
          <select value={status} onChange={(event) => setStatus(event.target.value)} className={fieldClasses} required>
            <option value="">Select status</option>
            {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>}
        <label className="space-y-1.5 text-xs font-medium text-muted-foreground">
          <span>Acknowledgement number{needsReceipt ? '' : ' (optional)'}</span>
          <input required={needsReceipt} value={acknowledgement} maxLength={40} onChange={(event) => setAcknowledgement(event.target.value)} className={fieldClasses} />
        </label>
        <label className="space-y-1.5 text-xs font-medium text-muted-foreground">
          <span>Note (optional)</span>
          <input value={note} maxLength={300} onChange={(event) => setNote(event.target.value)} className={fieldClasses} />
        </label>
        {error && <p role="alert" className="text-xs text-rose-300 sm:col-span-2">{error}</p>}
        <div className="sm:col-span-2">
          <button type="submit" disabled={saving || (needsReceipt ? !acknowledgement.trim() : !status)} className="inline-flex items-center gap-2 rounded-xl bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-60">
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            {needsReceipt ? 'Save submission receipt' : 'Save manual update'}
          </button>
        </div>
      </form>
      </details>}
    </section>
  );
};

export default ExternalStatusPanel;
