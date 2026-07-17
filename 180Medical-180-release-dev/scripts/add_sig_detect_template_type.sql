-- add_sig_detect_template_type.sql
-- Adds 'sig_detect' to the template_types lookup table.
-- Pipeline: PDF -> Page Images (all pages) -> Vision model per-page scan
-- Output:   document_output.signature_detection.signed_pages[]
-- Highlight: None — document_sources_coordinates is always {}
-- Safe to run multiple times (ON CONFLICT DO UPDATE).

INSERT INTO public.template_types (code, display_name, is_active, sort_order)
VALUES ('sig_detect', 'Signature Detection', TRUE, 4)
ON CONFLICT (code) DO UPDATE
SET
    display_name = EXCLUDED.display_name,
    is_active    = EXCLUDED.is_active,
    sort_order   = EXCLUDED.sort_order,
    updated_at   = NOW();

SELECT id, code, display_name, is_active, sort_order
FROM public.template_types
ORDER BY sort_order;
