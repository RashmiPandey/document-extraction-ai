-- Add template type lookup metadata.
-- Safe to run multiple times on PostgreSQL.
--
-- This replaces the old static templates.template_type / file_template_runs.template_type
-- string-column approach. Only two lookup values are seeded now:
--   default
--   ocr_only

CREATE TABLE IF NOT EXISTS public.template_types (
    id SERIAL PRIMARY KEY,
    code VARCHAR(30) NOT NULL UNIQUE,
    display_name VARCHAR(100) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO public.template_types (code, display_name, is_active, sort_order)
VALUES
    ('default', 'Default', TRUE, 1),
    ('ocr_only', 'OCR Only', TRUE, 2)
ON CONFLICT (code) DO UPDATE
SET
    display_name = EXCLUDED.display_name,
    is_active = EXCLUDED.is_active,
    sort_order = EXCLUDED.sort_order,
    updated_at = NOW();

ALTER TABLE public.templates
    ADD COLUMN IF NOT EXISTS template_type_id INTEGER;

UPDATE public.templates t
SET template_type_id = tt.id
FROM public.template_types tt
WHERE tt.code = 'default'
AND t.template_type_id IS NULL;

ALTER TABLE public.templates
    ALTER COLUMN template_type_id SET NOT NULL;

ALTER TABLE public.templates
    DROP CONSTRAINT IF EXISTS fk_templates_template_type_id;

ALTER TABLE public.templates
    ADD CONSTRAINT fk_templates_template_type_id
    FOREIGN KEY (template_type_id)
    REFERENCES public.template_types(id);

ALTER TABLE IF EXISTS public.file_template_runs
    ADD COLUMN IF NOT EXISTS template_type_id INTEGER;

UPDATE public.file_template_runs r
SET template_type_id = t.template_type_id
FROM public.templates t
WHERE r.template_id = t.template_id
AND r.template_type_id IS NULL;

UPDATE public.file_template_runs r
SET template_type_id = tt.id
FROM public.template_types tt
WHERE tt.code = 'default'
AND r.template_type_id IS NULL;

ALTER TABLE IF EXISTS public.file_template_runs
    ALTER COLUMN template_type_id SET NOT NULL;

ALTER TABLE IF EXISTS public.file_template_runs
    DROP CONSTRAINT IF EXISTS fk_file_template_runs_template_type_id;

ALTER TABLE IF EXISTS public.file_template_runs
    ADD CONSTRAINT fk_file_template_runs_template_type_id
    FOREIGN KEY (template_type_id)
    REFERENCES public.template_types(id);

-- After running this script, mark OCR-only templates explicitly.
-- Example:
-- UPDATE public.templates
-- SET template_type_id = (SELECT id FROM public.template_types WHERE code = 'ocr_only')
-- WHERE template_id = 22;
--
-- Optional for existing file_template_runs that should mirror current template type:
-- UPDATE public.file_template_runs r
-- SET template_type_id = t.template_type_id
-- FROM public.templates t
-- WHERE r.template_id = t.template_id;
