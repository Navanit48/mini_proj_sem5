import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowUpRight, ClipboardList, FileText, ListChecks, Loader2, RefreshCw } from 'lucide-react';
import api from '../lib/api';

const statusColors = {
  eligible: 'hsl(160, 84%, 39%)',
  partial: 'hsl(38, 92%, 60%)',
  notEligible: 'hsl(0, 62%, 55%)',
};

function documentOutcome(doc) {
  if (doc.status === 'failed') return 'Processing failed';
  if (doc.status === 'processing') return 'Processing';
  const result = doc.verification?.verification_status || doc.verification_status;
  switch (result) {
    case 'verified':
    case 'preliminary_match': return 'Preliminary match';
    case 'mismatch': return 'Profile mismatch';
    case 'unreadable': return 'Unreadable';
    case 'needs_review': return 'Needs review';
    default: return doc.status === 'completed' ? 'No recorded result' : 'Awaiting verification';
  }
}

const SummaryLink = ({ to, icon: Icon, label, value, detail }) => (
  <Link to={to} className="group rounded-2xl border border-border bg-card p-5 hover:border-primary/60 focus-visible:outline-primary">
    <div className="flex items-center justify-between text-muted-foreground">
      <Icon size={18} aria-hidden="true" /><ArrowUpRight size={16} aria-hidden="true" />
    </div>
    <h2 className="mt-4 text-sm font-medium">{label}</h2>
    <p className="my-1 text-3xl font-semibold tabular-nums">{value}</p>
    <p className="text-sm text-muted-foreground">{detail}</p>
  </Link>
);

const chartTooltipStyle = {
  backgroundColor: 'hsl(228, 14%, 10%)',
  border: '1px solid hsl(228, 12%, 22%)',
  borderRadius: '12px',
  color: 'hsl(220, 20%, 92%)',
};

const ChartPanel = ({ title, description, children, className = '' }) => (
  <section className={`bg-card border border-border/50 rounded-2xl p-5 sm:p-6 ${className}`}>
    <div className="mb-5">
      <h2 className="text-base font-semibold text-foreground">{title}</h2>
      <p className="text-sm text-muted-foreground mt-1">{description}</p>
    </div>
    {children}
  </section>
);

const EmptyChart = ({ message }) => (
  <div className="h-full flex items-center justify-center text-sm text-muted-foreground text-center px-4">
    {message}
  </div>
);

const AnalyticsPage = () => {
  const [analytics, setAnalytics] = useState({ eligibility: [], documents: [], checklists: [] });
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState({});

  const [revision, setRevision] = useState(0);

  useEffect(() => {
    setLoading(true);
    const controller = new AbortController();
    let active = true;
    const sources = [
      ['eligibility', () => api.get('/eligibility/history', { signal: controller.signal })],
      ['documents', () => api.get('/documents', { signal: controller.signal })],
      ['checklists', () => api.get('/checklists', { signal: controller.signal })],
    ];

    Promise.all(sources.map(async ([key, request]) => {
      try {
        const { data } = await request();
        return { key, data };
      } catch {
        return { key, error: true };
      }
    })).then((results) => {
      if (!active) return;
      const nextAnalytics = { eligibility: [], documents: [], checklists: [] };
      const nextErrors = {};

      results.forEach(({ key, data, error }) => {
        if (error) {
          nextErrors[key] = true;
          return;
        }
        if (key === 'eligibility') nextAnalytics.eligibility = data.checks || [];
        if (key === 'documents') nextAnalytics.documents = data.documents || [];
        if (key === 'checklists') nextAnalytics.checklists = data.checklists || [];
      });

      setAnalytics(nextAnalytics);
      setErrors(nextErrors);
      setLoading(false);
    });

    return () => { active = false; controller.abort(); };
  }, [revision]);

  const eligibilityTrend = [...analytics.eligibility]
    .sort((a, b) => new Date(a.checked_at) - new Date(b.checked_at))
    .map((check, index) => {
      const counts = { eligible: 0, partial: 0, notEligible: 0 };
      (check.results || []).forEach(({ match_percentage: percentage }) => {
        if (percentage >= 70) counts.eligible += 1;
        else if (percentage >= 40) counts.partial += 1;
        else counts.notEligible += 1;
      });
      return {
        date: check.checked_at
          ? new Date(check.checked_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
          : `Check ${index + 1}`,
        ...counts,
      };
    });

  const documentCounts = analytics.documents.reduce((counts, doc) => {
    const outcome = documentOutcome(doc);
    counts[outcome] = (counts[outcome] || 0) + 1;
    return counts;
  }, {});
  const documentBreakdown = Object.entries(documentCounts).sort((a, b) => b[1] - a[1]);

  const checklistProgress = analytics.checklists.map((checklist) => {
    const items = checklist.items || [];
    const completed = items.filter((item) => item.is_completed).length;
    return {
      id: checklist.id,
      scheme: checklist.scheme_name || 'Scheme',
      completed,
      remaining: Math.max(items.length - completed, 0),
    };
  }).filter((checklist) => checklist.completed + checklist.remaining > 0);

  const remainingTasks = checklistProgress.reduce((sum, row) => sum + row.remaining, 0);
  const latestCheck = eligibilityTrend.at(-1);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <span role="status" className="sr-only">Loading analytics</span>
        <Loader2 className="h-7 w-7 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.3 }}
      className="space-y-6"
    >
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div><h1 className="text-2xl sm:text-[28px] font-bold text-foreground tracking-tight">My Analytics</h1>
        <p className="text-sm text-muted-foreground mt-1.5">
          Trends from your saved eligibility checks, documents, and application checklists.
        </p>
        </div>
        <button type="button" onClick={() => setRevision(value => value + 1)} className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm hover:bg-muted">
          <RefreshCw size={15} aria-hidden="true" /> Refresh
        </button>
      </header>
      <div className="grid gap-4 sm:grid-cols-3">
        <SummaryLink to="/eligibility" icon={ListChecks} label="Eligible schemes" value={errors.eligibility || !latestCheck ? '—' : latestCheck.eligible}
          detail={errors.eligibility ? 'History unavailable' : latestCheck ? 'In your latest check' : 'Run your first check'} />
        <SummaryLink to="/documents" icon={FileText} label="Uploaded documents" value={errors.documents ? '—' : analytics.documents.length}
          detail={errors.documents ? 'Documents unavailable' : 'View documents and results'} />
        <SummaryLink to="/checklists" icon={ClipboardList} label="Open tasks" value={errors.checklists ? '—' : remainingTasks}
          detail={errors.checklists ? 'Checklists unavailable' : 'Across your saved checklists'} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <ChartPanel
          title="Eligibility check history"
          description="Scheme matches across your most recent 20 saved checks."
          className="xl:col-span-2"
        >
          {errors.eligibility ? (
            <div className="h-[280px]"><EmptyChart message="Eligibility history could not be loaded." /></div>
          ) : eligibilityTrend.length === 0 ? (
            <div className="h-[280px]"><EmptyChart message="Run an eligibility check to see your history here." /></div>
          ) : (
            <div className="h-[280px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={eligibilityTrend} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="hsl(228, 12%, 20%)" vertical={false} />
                  <XAxis dataKey="date" axisLine={false} tickLine={false} tick={{ fill: 'hsl(220, 10%, 58%)', fontSize: 12 }} />
                  <YAxis allowDecimals={false} axisLine={false} tickLine={false} tick={{ fill: 'hsl(220, 10%, 58%)', fontSize: 12 }} />
                  <Tooltip contentStyle={chartTooltipStyle} />
                  <Legend />
                  <Line type="monotone" dataKey="eligible" name="Eligible" stroke={statusColors.eligible} strokeWidth={2.5} dot={{ r: 3 }} />
                  <Line type="monotone" dataKey="partial" name="Partially eligible" stroke={statusColors.partial} strokeWidth={2.5} dot={{ r: 3 }} />
                  <Line type="monotone" dataKey="notEligible" name="Not eligible" stroke={statusColors.notEligible} strokeWidth={2.5} dot={{ r: 3 }} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartPanel>

        <ChartPanel title="Document verification" description="Processing and profile comparison outcomes for your uploads.">
          {errors.documents ? <p role="status">Couldn’t load documents. Use Refresh to retry.</p>
            : documentBreakdown.length === 0 ? <Link className="text-primary" to="/documents">Upload your first document →</Link>
            : <dl className="divide-y divide-border">
              {documentBreakdown.map(([label, count]) => (
                <div key={label} className="flex items-center justify-between gap-4 py-3 text-sm">
                  <dt>{label}</dt><dd className="font-semibold tabular-nums">{count}</dd>
                </div>
              ))}
            </dl>}
        </ChartPanel>

        <ChartPanel title="Checklist progress" description="Completed tasks out of the total for each scheme.">
          {errors.checklists ? <p role="status">Couldn’t load checklists. Use Refresh to retry.</p>
            : checklistProgress.length === 0 ? <Link className="text-primary" to="/checklists">View checklists to get started →</Link>
            : <ul className="space-y-4">
              {checklistProgress.map(({ id, scheme, completed, remaining }) => (
                <li key={id}>
                  <div className="mb-2 flex justify-between gap-4 text-sm">
                    <span>{scheme}</span><span className="shrink-0 tabular-nums">{completed} / {completed + remaining}</span>
                  </div>
                  <progress aria-label={scheme} value={completed} max={completed + remaining}
                    className="block h-2 w-full overflow-hidden rounded-full [&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-primary [&::-moz-progress-bar]:bg-primary" />
                </li>
              ))}
            </ul>}
        </ChartPanel>
      </div>
    </motion.div>
  );
};

export default AnalyticsPage;
