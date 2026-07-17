-- Add status used when extraction succeeds but PDF highlighting fails.
-- Safe to run multiple times on PostgreSQL.

ALTER TYPE public.upload_status ADD VALUE IF NOT EXISTS 'highlight_failed';
ALTER TYPE public.file_audit_status ADD VALUE IF NOT EXISTS 'ocr_failed';
ALTER TYPE public.file_audit_status ADD VALUE IF NOT EXISTS 'highlight_failed';
