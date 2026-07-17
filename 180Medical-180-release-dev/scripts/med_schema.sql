--
-- PostgreSQL database dump
--

\restrict OdYlcEH5MOertABahw5IqGhfrkw18NqyMyz6KM4BmsPhcqw1302vqlMfhGIBAuC

-- Dumped from database version 16.11
-- Dumped by pg_dump version 18.3 (Ubuntu 18.3-1.pgdg24.04+1)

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

--
-- Name: file_audit_status; Type: TYPE; Schema: public; Owner: -
--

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


--
-- Name: file_source; Type: TYPE; Schema: public; Owner: -
--

CREATE TYPE public.file_source AS ENUM (
    'UI',
    'API',
    'BatchJob/FTP'
);


--
-- Name: final_status; Type: TYPE; Schema: public; Owner: -
--

CREATE TYPE public.final_status AS ENUM (
    'Success',
    'Failed'
);


--
-- Name: priority; Type: TYPE; Schema: public; Owner: -
--

CREATE TYPE public.priority AS ENUM (
    'low',
    'medium',
    'high'
);


--
-- Name: upload_status; Type: TYPE; Schema: public; Owner: -
--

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


--
-- Name: user_role; Type: TYPE; Schema: public; Owner: -
--

CREATE TYPE public.user_role AS ENUM (
    'user',
    'superuser'
);


--
-- Name: trigger_set_timestamp(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.trigger_set_timestamp() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: batch_extractions; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: batch_extractions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.batch_extractions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: batch_extractions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.batch_extractions_id_seq OWNED BY public.batch_extractions.id;


--
-- Name: file_audit; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: file_audit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.file_audit_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: file_audit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.file_audit_id_seq OWNED BY public.file_audit.id;


--
-- Name: file_info; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: file_info_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.file_info_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: file_info_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.file_info_id_seq OWNED BY public.file_info.id;


--
-- Name: final_results; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: final_results_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.final_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: final_results_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.final_results_id_seq OWNED BY public.final_results.id;


--
-- Name: ocr_results; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ocr_results (
    id integer NOT NULL,
    file_id integer NOT NULL,
    page_number integer NOT NULL,
    extracted_text text NOT NULL,
    confidence double precision,
    word_coordinates jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: ocr_results_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ocr_results_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ocr_results_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ocr_results_id_seq OWNED BY public.ocr_results.id;


--
-- Name: password_reset_tokens; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.password_reset_tokens (
    id integer NOT NULL,
    user_id integer NOT NULL,
    token_hash character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    used_at timestamp with time zone
);


--
-- Name: password_reset_tokens_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.password_reset_tokens_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: password_reset_tokens_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.password_reset_tokens_id_seq OWNED BY public.password_reset_tokens.id;


--
-- Name: template_audit; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: template_audit_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.template_audit_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: template_audit_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.template_audit_id_seq OWNED BY public.template_audit.id;


--
-- Name: templates; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: templates_template_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.templates_template_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: templates_template_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.templates_template_id_seq OWNED BY public.templates.template_id;


--
-- Name: transaction; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transaction (
    transaction_id character varying(255) NOT NULL,
    started_at timestamp with time zone NOT NULL,
    total_blocks integer NOT NULL,
    total_files integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    session_id character varying(255),
    id integer NOT NULL,
    status character varying(50) DEFAULT 'pending'::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    reconciliation_alerted_at timestamp with time zone DEFAULT NULL
);


--
-- Name: transaction_block; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transaction_block (
    id integer NOT NULL,
    transaction_id character varying(255) NOT NULL,
    block_number integer NOT NULL,
    batch_size integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    transaction_fk integer NOT NULL
);


--
-- Name: transaction_block_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.transaction_block_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: transaction_block_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.transaction_block_id_seq OWNED BY public.transaction_block.id;


--
-- Name: transaction_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.transaction_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: transaction_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.transaction_id_seq OWNED BY public.transaction.id;


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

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


--
-- Name: users_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: users_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.users_id_seq OWNED BY public.users.id;


--
-- Name: batch_extractions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.batch_extractions ALTER COLUMN id SET DEFAULT nextval('public.batch_extractions_id_seq'::regclass);


--
-- Name: file_audit id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_audit ALTER COLUMN id SET DEFAULT nextval('public.file_audit_id_seq'::regclass);


--
-- Name: file_info id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_info ALTER COLUMN id SET DEFAULT nextval('public.file_info_id_seq'::regclass);


--
-- Name: final_results id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.final_results ALTER COLUMN id SET DEFAULT nextval('public.final_results_id_seq'::regclass);


--
-- Name: ocr_results id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ocr_results ALTER COLUMN id SET DEFAULT nextval('public.ocr_results_id_seq'::regclass);


--
-- Name: password_reset_tokens id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_tokens ALTER COLUMN id SET DEFAULT nextval('public.password_reset_tokens_id_seq'::regclass);


--
-- Name: template_audit id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.template_audit ALTER COLUMN id SET DEFAULT nextval('public.template_audit_id_seq'::regclass);


--
-- Name: templates template_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.templates ALTER COLUMN template_id SET DEFAULT nextval('public.templates_template_id_seq'::regclass);


--
-- Name: transaction id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction ALTER COLUMN id SET DEFAULT nextval('public.transaction_id_seq'::regclass);


--
-- Name: transaction_block id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction_block ALTER COLUMN id SET DEFAULT nextval('public.transaction_block_id_seq'::regclass);


--
-- Name: users id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users ALTER COLUMN id SET DEFAULT nextval('public.users_id_seq'::regclass);


--
-- Name: batch_extractions batch_extractions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.batch_extractions
    ADD CONSTRAINT batch_extractions_pkey PRIMARY KEY (id);


--
-- Name: file_audit file_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_pkey PRIMARY KEY (id);


--
-- Name: file_info file_info_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_pkey PRIMARY KEY (id);


--
-- Name: final_results final_results_file_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_file_id_key UNIQUE (file_id);


--
-- Name: final_results final_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_pkey PRIMARY KEY (id);


--
-- Name: ocr_results ocr_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ocr_results
    ADD CONSTRAINT ocr_results_pkey PRIMARY KEY (id);


--
-- Name: password_reset_tokens password_reset_tokens_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_pkey PRIMARY KEY (id);


--
-- Name: password_reset_tokens password_reset_tokens_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_token_hash_key UNIQUE (token_hash);


--
-- Name: template_audit template_audit_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_pkey PRIMARY KEY (id);


--
-- Name: templates templates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_pkey PRIMARY KEY (template_id);


--
-- Name: transaction_block transaction_block_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction_block
    ADD CONSTRAINT transaction_block_pkey PRIMARY KEY (id);


--
-- Name: transaction transaction_id_unique; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction
    ADD CONSTRAINT transaction_id_unique UNIQUE (transaction_id);


--
-- Name: transaction transaction_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction
    ADD CONSTRAINT transaction_pkey PRIMARY KEY (id);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: idx_batch_extractions_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_batch_extractions_file_id ON public.batch_extractions USING btree (file_id);


--
-- Name: idx_file_audit_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_audit_action ON public.file_audit USING btree (action);


--
-- Name: idx_file_audit_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_audit_created_at ON public.file_audit USING btree (created_at);


--
-- Name: idx_file_audit_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_audit_file_id ON public.file_audit USING btree (file_id);


--
-- Name: idx_file_audit_updated_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_audit_updated_at ON public.file_audit USING btree (updated_at);


--
-- Name: idx_file_audit_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_audit_user_id ON public.file_audit USING btree (user_id);


--
-- Name: idx_file_info_archived; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_info_archived ON public.file_info USING btree (is_archived);


--
-- Name: idx_file_info_deleted; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_info_deleted ON public.file_info USING btree (is_deleted);


--
-- Name: idx_file_info_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_info_status ON public.file_info USING btree (upload_status);


--
-- Name: idx_file_info_template_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_info_template_id ON public.file_info USING btree (template_id);


--
-- Name: idx_file_info_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_info_user_id ON public.file_info USING btree (user_id);


--
-- Name: idx_final_results_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_final_results_file_id ON public.final_results USING btree (file_id);


--
-- Name: idx_ocr_results_file_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ocr_results_file_id ON public.ocr_results USING btree (file_id);


--
-- Name: idx_ocr_results_page; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ocr_results_page ON public.ocr_results USING btree (file_id, page_number);


--
-- Name: idx_password_reset_tokens_token_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_password_reset_tokens_token_hash ON public.password_reset_tokens USING btree (token_hash);


--
-- Name: idx_password_reset_tokens_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_password_reset_tokens_user_id ON public.password_reset_tokens USING btree (user_id);


--
-- Name: idx_template_audit_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_template_audit_action ON public.template_audit USING btree (action);


--
-- Name: idx_template_audit_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_template_audit_created_at ON public.template_audit USING btree (created_at);


--
-- Name: idx_template_audit_template_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_template_audit_template_id ON public.template_audit USING btree (template_id);


--
-- Name: idx_template_audit_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_template_audit_user_id ON public.template_audit USING btree (user_id);


--
-- Name: idx_templates_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_templates_created_by ON public.templates USING btree (created_by);


--
-- Name: idx_templates_deleted; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_templates_deleted ON public.templates USING btree (is_deleted);


--
-- Name: idx_templates_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_templates_name ON public.templates USING btree (template_name);


--
-- Name: idx_templates_updated_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_templates_updated_by ON public.templates USING btree (updated_by);


--
-- Name: idx_transaction_block_transaction_fk; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_transaction_block_transaction_fk ON public.transaction_block USING btree (transaction_fk);


--
-- Name: idx_transaction_block_transaction_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_transaction_block_transaction_id ON public.transaction_block USING btree (transaction_id);


--
-- Name: idx_transaction_transaction_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_transaction_transaction_id ON public.transaction USING btree (transaction_id);


--
-- Name: idx_users_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_users_active ON public.users USING btree (is_active);


--
-- Name: idx_users_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_users_email ON public.users USING btree (email);


--
-- Name: idx_users_role; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_users_role ON public.users USING btree (role);


--
-- Name: file_info file_info_set_timestamp; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER file_info_set_timestamp BEFORE UPDATE ON public.file_info FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();


--
-- Name: final_results final_results_set_timestamp; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER final_results_set_timestamp BEFORE UPDATE ON public.final_results FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();


--
-- Name: templates templates_set_timestamp; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER templates_set_timestamp BEFORE UPDATE ON public.templates FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();


--
-- Name: users users_set_timestamp; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER users_set_timestamp BEFORE UPDATE ON public.users FOR EACH ROW EXECUTE FUNCTION public.trigger_set_timestamp();


--
-- Name: batch_extractions batch_extractions_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.batch_extractions
    ADD CONSTRAINT batch_extractions_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;


--
-- Name: file_audit file_audit_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;


--
-- Name: file_audit file_audit_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_audit
    ADD CONSTRAINT file_audit_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: file_info file_info_block_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_block_id_fkey FOREIGN KEY (block_id) REFERENCES public.transaction_block(id) ON DELETE SET NULL;


--
-- Name: file_info file_info_template_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.templates(template_id) ON DELETE RESTRICT;


--
-- Name: file_info file_info_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.file_info
    ADD CONSTRAINT file_info_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: final_results final_results_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.final_results
    ADD CONSTRAINT final_results_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;


--
-- Name: ocr_results ocr_results_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ocr_results
    ADD CONSTRAINT ocr_results_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.file_info(id) ON DELETE CASCADE;


--
-- Name: password_reset_tokens password_reset_tokens_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_tokens
    ADD CONSTRAINT password_reset_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: template_audit template_audit_template_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.templates(template_id) ON DELETE CASCADE;


--
-- Name: template_audit template_audit_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.template_audit
    ADD CONSTRAINT template_audit_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: templates templates_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: templates templates_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: transaction_block transaction_block_transaction_fk_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transaction_block
    ADD CONSTRAINT transaction_block_transaction_fk_fkey FOREIGN KEY (transaction_fk) REFERENCES public.transaction(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

\unrestrict OdYlcEH5MOertABahw5IqGhfrkw18NqyMyz6KM4BmsPhcqw1302vqlMfhGIBAuC
