-- Status loop, per-scheme required documents, authenticity signal, and rules for the remaining seeded schemes.

-- ─── 1. Post-submission application statuses ───────────────────────────────
ALTER TABLE public.applications
  DROP CONSTRAINT IF EXISTS applications_status_check,
  ADD CONSTRAINT applications_status_check CHECK (status IN (
    'submitted', 'under_review', 'ai_document_verification', 'ready_for_government_submission',
    'submitted_to_government', 'under_government_review', 'query_raised', 'approved', 'rejected'
  ));

ALTER TABLE public.applications
  ADD COLUMN IF NOT EXISTS acknowledgement_number TEXT,
  ADD COLUMN IF NOT EXISTS external_submitted_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS external_status_updated_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS last_nudged_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_applications_ack_number
  ON public.applications(acknowledgement_number)
  WHERE acknowledgement_number IS NOT NULL;

-- Events may repeat (for example query_raised twice), so the one-per-status rule is dropped.
-- The application service still de-duplicates AidFlow-owned internal stages.
ALTER TABLE public.application_events
  DROP CONSTRAINT IF EXISTS application_events_application_id_status_key,
  DROP CONSTRAINT IF EXISTS application_events_status_check,
  ADD CONSTRAINT application_events_status_check CHECK (status IN (
    'submitted', 'under_review', 'ai_document_verification', 'ready_for_government_submission',
    'submitted_to_government', 'under_government_review', 'query_raised', 'approved', 'rejected'
  ));

ALTER TABLE public.application_events
  ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'aidflow'
    CHECK (source IN ('aidflow', 'user', 'n8n'));

-- ─── 2. Authenticity signal on OCR results (Level 2 checks) ───────────────
ALTER TABLE public.ocr_results
  ADD COLUMN IF NOT EXISTS authenticity JSONB NOT NULL DEFAULT '{}'::jsonb;

-- ─── 3. Per-scheme required documents ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.scheme_required_documents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  scheme_id UUID NOT NULL REFERENCES public.schemes(id) ON DELETE CASCADE,
  doc_type TEXT NOT NULL
    CHECK (doc_type IN ('aadhaar', 'income_certificate', 'caste_certificate', 'bank_passbook', 'photo')),
  is_mandatory BOOLEAN NOT NULL DEFAULT TRUE,
  accepted_formats TEXT[] NOT NULL DEFAULT ARRAY['application/pdf', 'image/jpeg', 'image/png'],
  max_age_months SMALLINT CHECK (max_age_months IS NULL OR max_age_months > 0),
  notes TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (scheme_id, doc_type)
);

CREATE INDEX IF NOT EXISTS idx_scheme_required_documents_scheme
  ON public.scheme_required_documents(scheme_id);

ALTER TABLE public.scheme_required_documents ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS scheme_required_documents_read ON public.scheme_required_documents;
CREATE POLICY scheme_required_documents_read ON public.scheme_required_documents
  FOR SELECT TO authenticated USING (true);

GRANT SELECT ON public.scheme_required_documents TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.scheme_required_documents TO service_role;

-- Illustrative defaults based on the document types AidFlow can read today.
-- Confirm each list against the scheme's official guidelines before relying on it.
INSERT INTO public.scheme_required_documents (scheme_id, doc_type, is_mandatory, max_age_months, notes)
SELECT schemes.id, seeds.doc_type, seeds.is_mandatory, seeds.max_age_months, seeds.notes
FROM public.schemes AS schemes
JOIN (VALUES
  ('pradhan-mantri-awas-yojana', 'aadhaar', TRUE, NULL::smallint, 'Identity proof of the applicant'),
  ('pradhan-mantri-awas-yojana', 'income_certificate', TRUE, 12::smallint, 'Used to confirm EWS/LIG income band'),
  ('pradhan-mantri-awas-yojana', 'bank_passbook', TRUE, NULL, 'For the subsidy credit'),
  ('pradhan-mantri-awas-yojana', 'photo', FALSE, NULL, NULL),
  ('pm-kisan-samman-nidhi', 'aadhaar', TRUE, NULL, 'Aadhaar must match the land record name'),
  ('pm-kisan-samman-nidhi', 'bank_passbook', TRUE, NULL, 'Aadhaar-linked account for direct transfer'),
  ('pm-kisan-samman-nidhi', 'photo', FALSE, NULL, NULL),
  ('ayushman-bharat-pmjay', 'aadhaar', TRUE, NULL, 'Identity proof'),
  ('ayushman-bharat-pmjay', 'income_certificate', FALSE, 12, 'Helpful when not listed in SECC data'),
  ('sukanya-samriddhi-yojana', 'aadhaar', TRUE, NULL, 'Guardian identity proof'),
  ('sukanya-samriddhi-yojana', 'bank_passbook', FALSE, NULL, 'Used for the first deposit'),
  ('sukanya-samriddhi-yojana', 'photo', TRUE, NULL, 'Photograph of the girl child'),
  ('national-food-security-act', 'aadhaar', TRUE, NULL, 'Identity proof for every listed member'),
  ('national-food-security-act', 'income_certificate', TRUE, 12, 'Annual family income proof'),
  ('national-food-security-act', 'bank_passbook', FALSE, NULL, NULL),
  ('post-matric-scholarship-sc', 'aadhaar', TRUE, NULL, NULL),
  ('post-matric-scholarship-sc', 'caste_certificate', TRUE, NULL, 'SC caste certificate issued by a competent authority'),
  ('post-matric-scholarship-sc', 'income_certificate', TRUE, 12, 'Family income below the scheme limit'),
  ('post-matric-scholarship-sc', 'bank_passbook', TRUE, NULL, 'Student account for scholarship credit'),
  ('post-matric-scholarship-sc', 'photo', TRUE, NULL, NULL),
  ('mgnrega', 'aadhaar', TRUE, NULL, NULL),
  ('mgnrega', 'bank_passbook', TRUE, NULL, 'Wage payments are credited to the bank account'),
  ('mgnrega', 'photo', TRUE, NULL, 'Job card photograph'),
  ('stand-up-india', 'aadhaar', TRUE, NULL, NULL),
  ('stand-up-india', 'caste_certificate', FALSE, NULL, 'Required for SC/ST applicants'),
  ('stand-up-india', 'bank_passbook', TRUE, NULL, NULL),
  ('stand-up-india', 'photo', TRUE, NULL, NULL),
  ('pm-fasal-bima-yojana', 'aadhaar', TRUE, NULL, NULL),
  ('pm-fasal-bima-yojana', 'bank_passbook', TRUE, NULL, 'Premium and claim settlement account'),
  ('ujjwala-yojana-2', 'aadhaar', TRUE, NULL, NULL),
  ('ujjwala-yojana-2', 'bank_passbook', TRUE, NULL, NULL),
  ('ujjwala-yojana-2', 'income_certificate', FALSE, 12, 'Supports BPL status'),
  ('ujjwala-yojana-2', 'photo', TRUE, NULL, NULL),
  ('digital-india-internship', 'aadhaar', TRUE, NULL, NULL),
  ('digital-india-internship', 'photo', TRUE, NULL, NULL),
  ('atal-pension-yojana', 'aadhaar', TRUE, NULL, 'Aadhaar linked to the bank account'),
  ('atal-pension-yojana', 'bank_passbook', TRUE, NULL, 'Auto-debit account')
) AS seeds(slug, doc_type, is_mandatory, max_age_months, notes) ON schemes.slug = seeds.slug
ON CONFLICT (scheme_id, doc_type) DO NOTHING;

-- ─── 4. Rules for the remaining three seeded schemes ──────────────────────
-- "age" is derived from date_of_birth by the eligibility engine.
-- CGPA, citizenship and the girl child's relationship are not in the profile, so those
-- conditions stay in the scheme's eligibility summary and are not claimed by the rules.
INSERT INTO public.scheme_rules (scheme_id, rule_definition)
SELECT schemes.id, seeds.rule_definition
FROM public.schemes AS schemes
JOIN (VALUES
  ('sukanya-samriddhi-yojana', '{"operator":"and","conditions":[{"field":"gender","op":"eq","value":"female","label":"Account is for a girl child"},{"field":"age","op":"lte","value":10,"label":"Girl child is 10 years old or younger"}]}'::jsonb),
  ('pm-fasal-bima-yojana', '{"operator":"and","conditions":[{"field":"occupation","op":"eq","value":"farmer","label":"Applicant is a farmer growing notified crops"}]}'::jsonb),
  ('digital-india-internship', '{"operator":"and","conditions":[{"field":"occupation","op":"eq","value":"student","label":"Applicant is a student"},{"field":"age","op":"gte","value":18,"label":"Applicant is 18 or older"}]}'::jsonb)
) AS seeds(slug, rule_definition) ON schemes.slug = seeds.slug
WHERE NOT EXISTS (
  SELECT 1 FROM public.scheme_rules AS existing
  WHERE existing.scheme_id = schemes.id AND existing.is_active = TRUE
);
