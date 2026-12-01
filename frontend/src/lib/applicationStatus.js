export const STATUS_LABELS = {
  submitted: 'Submitted to AidFlow',
  under_review: 'Under Review',
  ai_document_verification: 'AI Preliminary Verification',
  ready_for_government_submission: 'Ready for Government Submission',
  submitted_to_government: 'Submitted to Government',
  under_government_review: 'Under Government Review',
  query_raised: 'Query Raised',
  approved: 'Approved',
  rejected: 'Rejected',
};

export const STATUS_TONES = {
  ready_for_government_submission: 'border-emerald-500/20 bg-emerald-500/10 text-emerald-300',
  submitted_to_government: 'border-sky-500/20 bg-sky-500/10 text-sky-300',
  under_government_review: 'border-sky-500/20 bg-sky-500/10 text-sky-300',
  query_raised: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  approved: 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300',
  rejected: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
};

// Statuses AidFlow moves by itself, so the tracker keeps polling while they last.
export const AIDFLOW_PROGRESSING = ['submitted', 'under_review', 'ai_document_verification'];

// Statuses a person can record after checking the official channel, with the reachable ones per current status.
export const EXTERNAL_OPTIONS = [
  ['submitted_to_government', 'Submitted on the official portal'],
  ['under_government_review', 'Under review by the department'],
  ['query_raised', 'Query raised / more documents asked'],
  ['approved', 'Approved'],
  ['rejected', 'Rejected'],
];

export const canRecordExternalStatus = (status) => (
  ['ready_for_government_submission', 'submitted_to_government', 'under_government_review', 'query_raised'].includes(status)
);
