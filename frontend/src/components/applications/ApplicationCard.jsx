import { ArrowRight, FileText } from 'lucide-react';
import { Link } from 'react-router-dom';
import { cn } from '../../lib/utils';
import { STATUS_LABELS, STATUS_TONES } from '../../lib/applicationStatus';

const ApplicationCard = ({ application }) => (
  <article className="rounded-2xl border border-border/60 bg-card p-5">
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <p className="text-xs text-muted-foreground">{application.application_code}{application.acknowledgement_number?.startsWith('DEMO-') && " · Sandbox"}</p>
        <h3 className="mt-1 truncate text-base font-semibold text-foreground">{application.scheme_name}</h3>
      </div>
      <span className={cn(
        'shrink-0 rounded-full border px-2.5 py-1 text-[11px] font-medium',
        STATUS_TONES[application.status] || 'border-border bg-secondary/50 text-muted-foreground',
      )}>
        {STATUS_LABELS[application.status] || 'In progress'}
      </span>
    </div>

    <div className="mt-4 flex items-center gap-2 text-xs text-muted-foreground">
      <FileText className="h-3.5 w-3.5" />
      {application.documents?.length || 0} attached document(s)
      <span className="ml-auto">{new Date(application.submitted_at).toLocaleDateString('en-IN')}</span>
    </div>

    <Link
      to={`/applications/${application.id}`}
      className="mt-4 inline-flex items-center gap-1.5 text-sm font-medium text-primary hover:underline"
    >
      Track application <ArrowRight className="h-4 w-4" />
    </Link>
  </article>
);

export default ApplicationCard;
