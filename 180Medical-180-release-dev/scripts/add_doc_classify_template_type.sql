-- add_doc_classify_template_type.sql
-- ────────────────────────────────────
-- Adds the 'doc_classify' template type to the template_types lookup table.
--
-- Pipeline:  PaddleOCR-VL (OCR all pages) → GPT-OSS 120B (single-shot classify)
-- Output:    document_output.document_classification.classified_types
-- Highlight: None — document_sources_coordinates is always {}
--
-- Safe to run multiple times (ON CONFLICT DO UPDATE).
-- Run this BEFORE creating any doc_classify templates via the API.
--
-- Usage:
--   PGPASSWORD=<password> psql -U <user> -d <dbname> -f add_doc_classify_template_type.sql

INSERT INTO public.template_types (code, display_name, is_active, sort_order)
VALUES ('doc_classify', 'Document Classification', TRUE, 3)
ON CONFLICT (code) DO UPDATE
SET
    display_name = EXCLUDED.display_name,
    is_active    = EXCLUDED.is_active,
    sort_order   = EXCLUDED.sort_order,
    updated_at   = NOW();

-- Verify the row was inserted/updated
SELECT id, code, display_name, is_active, sort_order
FROM public.template_types
ORDER BY sort_order;
