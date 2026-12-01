import { AlertTriangle, CheckCircle2, Clock3, FileWarning, FileX2 } from 'lucide-react';
import { cn } from '../../lib/utils';

const STATUS_STYLES = {
  ready: { label: 'Ready', icon: CheckCircle2, className: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300' },
  manual_photo: { label: 'Visual review', icon: FileWarning, className: 'border-amber-500/30 text-amber-300' },
  processing: { label: 'Reading…', icon: Clock3, className: 'border-sky-500/30 bg-sky-500/10 text-sky-300' },
  needs_review: { label: 'Needs review', icon: FileWarning, className: 'border-amber-500/30 bg-amber-500/10 text-amber-300' },
  expired: { label: 'Too old', icon: FileWarning, className: 'border-amber-500/30 bg-amber-500/10 text-amber-300' },
  missing: { label: 'Missing', icon: FileX2, className: 'border-rose-500/30 bg-rose-500/10 text-rose-300' },
};

/** Shows what this scheme asks for and how the person's uploaded documents measure up. */
const RequiredDocumentsPanel = ({ gap }) => {
  if (!gap?.configured) return null;

  return (
    <section className="rounded-2xl border border-border/60 bg-card p-5 sm:p-6" aria-labelledby="required-docs-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="required-docs-heading" className="font-semibold text-foreground">AidFlow document checklist</h2>
        <span className={cn(
          'rounded-full border px-2.5 py-0.5 text-[11px] font-medium',
          gap.complete ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300' : 'border-amber-500/30 bg-amber-500/10 text-amber-300',
        )}>
          {gap.completeness_percent}% of required attachments available
        </span>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">Illustrative requirements. Confirm the current list on the official scheme portal.</p>
      <ul className="mt-4 space-y-2">
        {gap.requirements.map((item) => {
          const style = STATUS_STYLES[item.status] || STATUS_STYLES.missing;
          const Icon = style.icon;
          return (
            <li key={item.doc_type} className="flex items-start justify-between gap-3 rounded-xl border border-border/50 bg-secondary/20 p-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-foreground">
                  {item.label}
                  <span className="ml-2 text-[11px] font-normal text-muted-foreground">{item.is_mandatory ? 'Required' : 'Optional'}</span>
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">{item.reason}</p>
                {item.notes && <p className="mt-0.5 text-[11px] text-muted-foreground/80">{item.notes}</p>}
              </div>
              <span className={cn('inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium', style.className)}>
                <Icon className="h-3.5 w-3.5" />{style.label}
              </span>
            </li>
          );
        })}
      </ul>
      {!gap.complete && (
        <p className="mt-4 flex gap-2 text-xs text-amber-200/85">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          Still needed: {gap.blocking.join(', ')}. Upload or fix these on the Documents page before submitting on the official portal.
        </p>
      )}
    </section>
  );
};

export default RequiredDocumentsPanel;
