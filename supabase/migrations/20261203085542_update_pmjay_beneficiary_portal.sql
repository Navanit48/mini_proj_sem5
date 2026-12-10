UPDATE public.schemes
SET application_url = 'https://beneficiary.nha.gov.in/'
WHERE slug = 'ayushman-bharat-pmjay'
  AND application_url IN ('https://pmjay.gov.in', 'https://pmjay.gov.in/');
