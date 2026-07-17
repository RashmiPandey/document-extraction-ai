-- Truncate all tables (delete all data)
TRUNCATE TABLE public.batch_extractions CASCADE;
TRUNCATE TABLE public.file_audit CASCADE;
TRUNCATE TABLE public.file_info CASCADE;
TRUNCATE TABLE public.final_results CASCADE;
TRUNCATE TABLE public.ocr_results CASCADE;
TRUNCATE TABLE public.password_reset_tokens CASCADE;
TRUNCATE TABLE public.template_audit CASCADE;
TRUNCATE TABLE public.templates CASCADE;
TRUNCATE TABLE public.transaction CASCADE;
TRUNCATE TABLE public.transaction_block CASCADE;
TRUNCATE TABLE public.users CASCADE;

-- Drop all indexes
DROP INDEX IF EXISTS public.idx_batch_extractions_file_id;
DROP INDEX IF EXISTS public.idx_file_audit_action;
DROP INDEX IF EXISTS public.idx_file_audit_created_at;
DROP INDEX IF EXISTS public.idx_file_audit_file_id;
DROP INDEX IF EXISTS public.idx_file_audit_updated_at;
DROP INDEX IF EXISTS public.idx_file_audit_user_id;
DROP INDEX IF EXISTS public.idx_file_info_archived;
DROP INDEX IF EXISTS public.idx_file_info_deleted;
DROP INDEX IF EXISTS public.idx_file_info_status;
DROP INDEX IF EXISTS public.idx_file_info_template_id;
DROP INDEX IF EXISTS public.idx_file_info_user_id;
DROP INDEX IF EXISTS public.idx_final_results_file_id;
DROP INDEX IF EXISTS public.idx_ocr_results_file_id;
DROP INDEX IF EXISTS public.idx_ocr_results_page;
DROP INDEX IF EXISTS public.idx_password_reset_tokens_token_hash;
DROP INDEX IF EXISTS public.idx_password_reset_tokens_user_id;
DROP INDEX IF EXISTS public.idx_template_audit_action;
DROP INDEX IF EXISTS public.idx_template_audit_created_at;
DROP INDEX IF EXISTS public.idx_template_audit_template_id;
DROP INDEX IF EXISTS public.idx_template_audit_user_id;
DROP INDEX IF EXISTS public.idx_templates_created_by;
DROP INDEX IF EXISTS public.idx_templates_deleted;
DROP INDEX IF EXISTS public.idx_templates_name;
DROP INDEX IF EXISTS public.idx_templates_updated_by;
DROP INDEX IF EXISTS public.idx_transaction_block_transaction_fk;
DROP INDEX IF EXISTS public.idx_transaction_block_transaction_id;
DROP INDEX IF EXISTS public.idx_transaction_transaction_id;
DROP INDEX IF EXISTS public.idx_users_active;
DROP INDEX IF EXISTS public.idx_users_email;
DROP INDEX IF EXISTS public.idx_users_role;

-- Drop all functions
DROP FUNCTION IF EXISTS public.trigger_set_timestamp;

-- Drop all sequences
DROP SEQUENCE IF EXISTS public.batch_extractions_id_seq;
DROP SEQUENCE IF EXISTS public.file_audit_id_seq;
DROP SEQUENCE IF EXISTS public.file_info_id_seq;
DROP SEQUENCE IF EXISTS public.final_results_id_seq;
DROP SEQUENCE IF EXISTS public.ocr_results_id_seq;
DROP SEQUENCE IF EXISTS public.password_reset_tokens_id_seq;
DROP SEQUENCE IF EXISTS public.template_audit_id_seq;
DROP SEQUENCE IF EXISTS public.templates_template_id_seq;
DROP SEQUENCE IF EXISTS public.transaction_id_seq;
DROP SEQUENCE IF EXISTS public.transaction_block_id_seq;
DROP SEQUENCE IF EXISTS public.users_id_seq;

-- Drop all custom types
DROP TYPE IF EXISTS public.file_audit_status;
DROP TYPE IF EXISTS public.file_source;
DROP TYPE IF EXISTS public.final_status;
DROP TYPE IF EXISTS public.priority;
DROP TYPE IF EXISTS public.upload_status;
DROP TYPE IF EXISTS public.user_role;

-- Drop all triggers
DROP TRIGGER IF EXISTS file_info_set_timestamp ON public.file_info;
DROP TRIGGER IF EXISTS final_results_set_timestamp ON public.final_results;
DROP TRIGGER IF EXISTS templates_set_timestamp ON public.templates;
DROP TRIGGER IF EXISTS users_set_timestamp ON public.users;

-- Drop all constraints
ALTER TABLE public.batch_extractions DROP CONSTRAINT IF EXISTS batch_extractions_pkey;
ALTER TABLE public.file_audit DROP CONSTRAINT IF EXISTS file_audit_pkey;
ALTER TABLE public.file_info DROP CONSTRAINT IF EXISTS file_info_pkey;
ALTER TABLE public.final_results DROP CONSTRAINT IF EXISTS final_results_pkey;
ALTER TABLE public.ocr_results DROP CONSTRAINT IF EXISTS ocr_results_pkey;
ALTER TABLE public.password_reset_tokens DROP CONSTRAINT IF EXISTS password_reset_tokens_pkey;
ALTER TABLE public.template_audit DROP CONSTRAINT IF EXISTS template_audit_pkey;
ALTER TABLE public.templates DROP CONSTRAINT IF EXISTS templates_pkey;
ALTER TABLE public.transaction_block DROP CONSTRAINT IF EXISTS transaction_block_pkey;
ALTER TABLE public.transaction DROP CONSTRAINT IF EXISTS transaction_pkey;
ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_pkey;

ALTER TABLE public.final_results DROP CONSTRAINT IF EXISTS final_results_file_id_key;
ALTER TABLE public.password_reset_tokens DROP CONSTRAINT IF EXISTS password_reset_tokens_token_hash_key;
ALTER TABLE public.transaction DROP CONSTRAINT IF EXISTS transaction_id_unique;
ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_email_key;

-- Drop all foreign key constraints
ALTER TABLE public.batch_extractions DROP CONSTRAINT IF EXISTS batch_extractions_file_id_fkey;
ALTER TABLE public.file_audit DROP CONSTRAINT IF EXISTS file_audit_file_id_fkey;
ALTER TABLE public.file_audit DROP CONSTRAINT IF EXISTS file_audit_user_id_fkey;
ALTER TABLE public.file_info DROP CONSTRAINT IF EXISTS file_info_block_id_fkey;
ALTER TABLE public.file_info DROP CONSTRAINT IF EXISTS file_info_template_id_fkey;
ALTER TABLE public.file_info DROP CONSTRAINT IF EXISTS file_info_user_id_fkey;
ALTER TABLE public.final_results DROP CONSTRAINT IF EXISTS final_results_file_id_fkey;
ALTER TABLE public.ocr_results DROP CONSTRAINT IF EXISTS ocr_results_file_id_fkey;
ALTER TABLE public.password_reset_tokens DROP CONSTRAINT IF EXISTS password_reset_tokens_user_id_fkey;
ALTER TABLE public.template_audit DROP CONSTRAINT IF EXISTS template_audit_template_id_fkey;
ALTER TABLE public.template_audit DROP CONSTRAINT IF EXISTS template_audit_user_id_fkey;
ALTER TABLE public.templates DROP CONSTRAINT IF EXISTS templates_created_by_fkey;
ALTER TABLE public.templates DROP CONSTRAINT IF EXISTS templates_updated_by_fkey;
ALTER TABLE public.transaction_block DROP CONSTRAINT IF EXISTS transaction_block_transaction_fk_fkey;

-- Drop all tables
DROP TABLE IF EXISTS public.batch_extractions;
DROP TABLE IF EXISTS public.file_audit;
DROP TABLE IF EXISTS public.file_info;
DROP TABLE IF EXISTS public.final_results;
DROP TABLE IF EXISTS public.ocr_results;
DROP TABLE IF EXISTS public.password_reset_tokens;
DROP TABLE IF EXISTS public.template_audit;
DROP TABLE IF EXISTS public.templates;
DROP TABLE IF EXISTS public.transaction;
DROP TABLE IF EXISTS public.transaction_block;
DROP TABLE IF EXISTS public.users;