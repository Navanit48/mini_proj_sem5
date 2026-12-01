import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import api from '../../lib/api';
import { EXTERNAL_OPTIONS, canRecordExternalStatus } from '../../lib/applicationStatus';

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

  if (!canRecordExternalStatus(application.status)) return null;

  const options = EXTERNAL_OPTIONS.filter(([value]) => value !== application.status);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!status) return;
    setSaving(true);
    setError('');
    try {
      const { data } = await api.post(`/applications/${application.id}/external-status`, {
        status,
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
      <h2 id="update-status-heading" className="font-semibold text-foreground">Update status</h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Submit on the scheme's official portal, then record what it shows here. If you forward the department's emails to AidFlow's n8n workflow, this updates by itself.
      </p>
      {application.acknowledgement_number && (
        <p className="mt-3 text-xs text-muted-foreground">Acknowledgement number: <strong className="text-foreground">{application.acknowledgement_number}</strong></p>
      )}
      <form onSubmit={handleSubmit} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="space-y-1.5 text-xs font-medium text-muted-foreground sm:col-span-2">
          <span>What does the official channel show?</span>
          <select value={status} onChange={(event) => setStatus(event.target.value)} className={fieldClasses} required>
            <option value="">Select status</option>
            {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="space-y-1.5 text-xs font-medium text-muted-foreground">
          <span>Acknowledgement number (optional)</span>
          <input value={acknowledgement} maxLength={40} onChange={(event) => setAcknowledgement(event.target.value)} className={fieldClasses} />
        </label>
        <label className="space-y-1.5 text-xs font-medium text-muted-foreground">
          <span>Note (optional)</span>
          <input value={note} maxLength={300} onChange={(event) => setNote(event.target.value)} className={fieldClasses} />
        </label>
        {error && <p role="alert" className="text-xs text-rose-300 sm:col-span-2">{error}</p>}
        <div className="sm:col-span-2">
          <button type="submit" disabled={saving || !status} className="inline-flex items-center gap-2 rounded-xl bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-60">
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            Save status
          </button>
        </div>
      </form>
    </section>
  );
};

export default ExternalStatusPanel;
