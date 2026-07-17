-- Additive schema for multi-template combined output flow.
-- Safe to run multiple times.

CREATE TABLE IF NOT EXISTS public.file_template_runs (
    id SERIAL PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES public.file_info(id) ON DELETE CASCADE,
    template_id INTEGER NOT NULL REFERENCES public.templates(template_id) ON DELETE RESTRICT,
    template_name VARCHAR(255) NOT NULL DEFAULT '',
    template_type_id INTEGER NOT NULL REFERENCES public.template_types(id),
    selection_order INTEGER NOT NULL DEFAULT 1,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    error_stage VARCHAR(100),
    error_message TEXT,
    highlighted_pdf_path VARCHAR(1000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_file_template_runs_file_template UNIQUE (file_id, template_id)
);

CREATE INDEX IF NOT EXISTS idx_file_template_runs_file_id ON public.file_template_runs(file_id);
CREATE INDEX IF NOT EXISTS idx_file_template_runs_template_id ON public.file_template_runs(template_id);
CREATE INDEX IF NOT EXISTS idx_file_template_runs_status ON public.file_template_runs(status);

CREATE TABLE IF NOT EXISTS public.template_run_results (
    id SERIAL PRIMARY KEY,
    template_run_id INTEGER NOT NULL UNIQUE REFERENCES public.file_template_runs(id) ON DELETE CASCADE,
    merged_data JSONB NOT NULL,
    extraction_metadata JSONB,
    validation_passed BOOLEAN DEFAULT FALSE,
    validation_errors JSONB,
    confidence_score DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_template_run_results_template_run_id ON public.template_run_results(template_run_id);

CREATE TABLE IF NOT EXISTS public.template_run_batch_extractions (
    id SERIAL PRIMARY KEY,
    template_run_id INTEGER NOT NULL REFERENCES public.file_template_runs(id) ON DELETE CASCADE,
    batch_number INTEGER NOT NULL,
    page_range VARCHAR(50),
    batch_data JSONB NOT NULL,
    confidence DOUBLE PRECISION,
    processing_time_ms INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_template_run_batch_extractions_run_batch UNIQUE (template_run_id, batch_number)
);

CREATE INDEX IF NOT EXISTS idx_template_run_batch_extractions_template_run_id
    ON public.template_run_batch_extractions(template_run_id);
