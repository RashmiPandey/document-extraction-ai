-- Add 'review_required' to the upload_status and file_audit_status enums in the database.
-- Safe to run multiple times on PostgreSQL.

ALTER TYPE public.upload_status ADD VALUE IF NOT EXISTS 'review_required';
ALTER TYPE public.file_audit_status ADD VALUE IF NOT EXISTS 'review_required';
