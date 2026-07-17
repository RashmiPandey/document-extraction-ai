-- PostgreSQL database dump
-- Dumped from database version 16.11
-- Dumped by pg_dump version 18.3 (Ubuntu 18.3-1.pgdg24.04+1)

-- Configuration settings
SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

-- Custom data types
CREATE TYPE public.file_audit_status AS ENUM (
    'pending',
    'queued',
    'uploaded',
    'processing',
    'analyzing',
    'processed',
    'completed',
    'failed',
    'ocr_failed',
    'highlight_failed',
    'deleted'
);

CREATE TYPE public.file_source AS ENUM (
    'UI',
    'API',
    'BatchJob/FTP'
);

CREATE TYPE public.final_status AS ENUM (
    'Success',
    'Failed'
);

CREATE TYPE public.priority AS ENUM (
    'low',
    'medium',
    'high'
);

CREATE TYPE public.upload_status AS ENUM (
    'pending',
    'queued',
    'uploaded',
    'processing',
    'analyzing',
    'processed',
    'completed',
    'failed',
    'ocr_failed',
    'highlight_failed'
);

CREATE TYPE public.user_role AS ENUM (
    'user',
    'superuser'
);

-- Utility function
CREATE FUNCTION public.trigger_set_timestamp() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$;

-- Table definitions
SET default_tablespace = '';
SET default_table_access_method = heap;

-- Batch extractions table
CREATE TABLE public.batch_extractions (
    id integer NOT NULL,
    file_id integer NOT NULL,
    batch_number integer NOT NULL,
    page_range character varying(50),
    batch_data jsonb NOT NULL,
    confidence double precision,
    processing_time_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

-- File audit table
CREATE TABLE public.file_audit (
    id integer NOT NULL,
    user_id integer,
    user_name character varying(255),
    user_role public.user_role,
    file_id integer NOT NULL,
    template_name character varying(255),
    action character varying(20) NOT NULL,
    changes jsonb,
    file_source public.file_source NOT NULL,
    trace_id character varying(255),
    completion_timestamp timestamp with time zone,
    status public.file_audit_status,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

-- File info table
CREATE TABLE public.file_info (
    id integer NOT NULL,
    user_id integer NOT NULL,
    original_filename character varying(500) NOT NULL,
    secure_filename character varying(500) NOT NULL,
    file_path character varying(1000) NOT NULL,
    file_size bigint NOT NULL,
    mime_type character varying(100),
    upload_status public.upload_status DEFAULT 'pending'::public.upload_status NOT NULL,
    priority integer DEFAULT 2 NOT NULL,
    block_id integer,
    document_id bigint,
    ordinal integer,
    source character varying(50) DEFAULT 'API'::character varying NOT NULL,
    template_id integer NOT NULL,
    trace_id character varying(255) NOT NULL,
    is_archived boolean DEFAULT false NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL,
    error_message text,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    session_id character varying(255),
    ocr_confidence_score double precision
);

-- Final results table
CREATE TABLE public.final_results (
    id integer NOT NULL,
    file_id integer NOT NULL,
    merged_data jsonb NOT NULL,
    validation_passed boolean DEFAULT false,
    validation_errors jsonb,
    confidence_score double precision,
    processing_time_seconds integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone,
    extraction_metadata jsonb
);

-- OCR results table
CREATE TABLE public.ocr_results (
    id integer NOT NULL,
    file_id integer NOT NULL,
    page_number integer NOT NULL,
    extracted_text text NOT NULL,
    confidence double precision,
    word_coordinates jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Password reset tokens table
CREATE TABLE public.password_reset_tokens (
    id integer NOT NULL,
    user_id integer NOT NULL,
    token_hash character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    used_at timestamp with time zone
);

-- Template audit table
CREATE TABLE public.template_audit (
    id integer NOT NULL,
    user_id integer NOT NULL,
    user_name character varying(255),
    template_id integer NOT NULL,
    action character varying(20) NOT NULL,
    old_json jsonb,
    changes jsonb,
    template_status boolean,
    trace_id character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Templates table
CREATE TABLE public.template_types (
    id integer NOT NULL,
    code character varying(30) NOT NULL,
    display_name character varying(100) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.templates (
    template_id integer NOT NULL,
    template_name character varying(255) NOT NULL,
    template_description text,
    primary_medical_context character varying(500),
    template_type_id integer NOT NULL,
    template jsonb NOT NULL,
    created_by integer NOT NULL,
    updated_by integer,
    is_deleted boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    trace_id character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Transaction table
CREATE TABLE public.transaction (
    transaction_id character varying(255) NOT NULL,
    started_at timestamp with time zone NOT NULL,
    total_blocks integer NOT NULL,
    total_files integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    session_id character varying(255),
    id integer NOT NULL,
    status character varying(50) DEFAULT 'pending'::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Transaction block table
CREATE TABLE public.transaction_block (
    id integer NOT NULL,
    transaction_id character varying(255) NOT NULL,
    block_number integer NOT NULL,
    batch_size integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    transaction_fk integer NOT NULL
);

-- Users table
CREATE TABLE public.users (
    id integer NOT NULL,
    first_name character varying(255) NOT NULL,
    last_name character varying(255) NOT NULL,
    email character varying(255) NOT NULL,
    hashed_password character varying(255) NOT NULL,
    role public.user_role DEFAULT 'user'::public.user_role NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Sequences
CREATE SEQUENCE public.batch_extractions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.file_audit_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.file_info_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.final_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.ocr_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.password_reset_tokens_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.template_audit_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.templates_template_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.transaction_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.transaction_block_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE SEQUENCE public.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

-- Default values
ALTER TABLE ONLY public.batch_extractions ALTER COLUMN id SET DEFAULT nextval('public.batch_extractions_id_seq'::regclass);
ALTER TABLE ONLY public.file_audit ALTER COLUMN id SET DEFAULT nextval('public.file_audit_id_seq'::regclass);
ALTER TABLE ONLY public.file_info ALTER COLUMN id SET DEFAULT nextval('public.file_info_id_seq'::regclass);
ALTER TABLE ONLY public.final_results ALTER COLUMN id SET DEFAULT nextval('public.final_results_id_seq'::regclass);
ALTER TABLE ONLY public.ocr_results ALTER COLUMN id SET DEFAULT nextval('public.ocr_results_id_seq'::regclass);
ALTER TABLE ONLY public.password_reset_tokens ALTER COLUMN id SET DEFAULT nextval('public.password_reset_tokens_id_seq'::regclass);
ALTER TABLE ONLY public.template_audit ALTER COLUMN id SET DEFAULT nextval('public.template_audit_id_seq'::regclass);
ALTER TABLE ONLY public.templates ALTER COLUMN template_id SET DEFAULT nextval('public.templates_template_id_seq'::regclass);
ALTER TABLE ONLY public.transaction ALTER COLUMN id SET DEFAULT nextval('public.transaction_id_seq'::regclass);
ALTER TABLE ONLY public.transaction_block ALTER COLUMN id SET DEFAULT nextval('public.transaction_block_id_seq'::regclass);
ALTER TABLE ONLY public.users ALTER COLUMN id SET DEFAULT nextval('public.users_id_seq'::regclass);

-- Primary keys
ALTER TABLE ONLY public.batch_extractions
    ADD CONSTRAINT batch_extractions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.ocr_results
    ADD CONSTRAINT ocr_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_pkey PRIMARY KEY (template_id);

ALTER TABLE ONLY public.transaction_block
    ADD CONSTRAINT transaction_block_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.transaction
    ADD CONSTRAINT transaction_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

-- Unique constraints
ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_file_id_key UNIQUE (file_id);

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_token_hash_key UNIQUE (token_hash);

ALTER TABLE ONLY public.transaction
    ADD CONSTRAINT transaction_id_unique UNIQUE (transaction_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);

-- Indexes
CREATE INDEX idx_batch_extractions_file_id ON public.batch_extractions USING btree (file_id);
CREATE INDEX idx_file_audit_action ON public.file_audit USING btree (action);
CREATE INDEX idx_file_audit_created_at ON public.file_audit USING btree (created_at);
CREATE INDEX idx_file_audit_file_id ON public.file_audit USING btree (file_id);
CREATE INDEX idx_file_audit_updated_at ON public.file_audit USING btree (updated_at);
CREATE INDEX idx_file_audit_user_id ON public.file_audit USING btree (user_id);
CREATE INDEX idx_file_info_archived ON public.file_info USING btree (is_archived);
CREATE INDEX idx_file_info_deleted ON public.file_info USING btree (is_deleted);
CREATE INDEX idx_file_info_status ON public.file_info USING btree (upload_status);
CREATE INDEX idx_file_info_template_id ON public.file_info USING btree (template_id);
CREATE INDEX idx_file_info_user_id ON public.file_info USING btree (user_id);
CREATE INDEX idx_final_results_file_id ON public.final_results USING btree (file_id);
CREATE INDEX idx_ocr_results_file_id ON public.ocr_results USING btree (file_id);
CREATE INDEX idx_ocr_results_page ON public.ocr_results USING btree (file_id, page_number);
CREATE INDEX idx_password_reset_tokens_token_hash ON public.password_reset_tokens USING btree (token_hash);
CREATE INDEX idx_password_reset_tokens_user_id ON public.password_reset_tokens USING btree (user_id);
CREATE INDEX idx_template_audit_action ON public.template_audit USING btree (action);
CREATE INDEX idx_template_audit_created_at ON public.template_audit USING btree (created_at);
CREATE INDEX idx_template_audit_template_id ON public.template_audit USING btree (template_id);
CREATE INDEX idx_template_audit_user_id ON public.template_audit USING btree (user_id);
CREATE INDEX idx_templates_created_by ON public.templates USING btree (created_by);
CREATE INDEX idx_templates_deleted ON public.templates USING btree (is_deleted);
CREATE INDEX idx_templates_name ON public.templates USING btree (template_name);
CREATE INDEX idx_templates_updated_by ON public.templates USING btree (updated_by);
CREATE INDEX idx_transaction_block_transaction_fk ON public.transaction_block USING btree (transaction_fk);
CREATE INDEX idx_transaction_block_transaction_id ON public.transaction_block USING btree (transaction_id);
CREATE INDEX idx_transaction_transaction_id ON public.transaction USING btree (transaction_id);
CREATE INDEX idx_users_active ON public.users USING btree (is_active);
CREATE INDEX idx_users_email ON public.users USING btree (email);
CREATE INDEX idx_users_role ON public.users USING btree (role);

-- Triggers
CREATE TRIGGER file_info_set_timestamp BEFORE UPDATE ON public.file_info FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();
CREATE TRIGGER final_results_set_timestamp BEFORE UPDATE ON public.final_results FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();
CREATE TRIGGER templates_set_timestamp BEFORE UPDATE ON public.templates FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();
CREATE TRIGGER users_set_timestamp BEFORE UPDATE ON public.users FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();

-- Foreign key constraints
ALTER TABLE ONLY public.batch_extractions
    ADD CONSTRAINT batch_extractions_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_block_id_fkey FOREIGN KEY (block_id) REFERENCES public.transaction_block(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.templates(template_id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.ocr_results
    ADD CONSTRAINT ocr_results_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.templates(template_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.transaction_block
    ADD CONSTRAINT transaction_block_transaction_fk_fkey FOREIGN KEY (transaction_fk) REFERENCES public.transaction(id) ON DELETE CASCADE;
