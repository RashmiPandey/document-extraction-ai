from typing import Optional, Any
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


def _coerce_optional_int(value: Any) -> Optional[int]:
    """Normalize blank environment values to None for optional integer settings."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped_value = value.strip()
        if not stripped_value:
            return None
        value = stripped_value
    parsed_value = int(value)
    if parsed_value < 0:
        raise ValueError("value must be greater than or equal to 0")
    return parsed_value


class Settings(BaseSettings):
    """Application settings"""
    
    # Application
    app_name: str = "180Medical API"
    debug: bool = Field(False, env="DEBUG")
    environment: str = Field("development", env="ENVIRONMENT")
    
    # Security
    secret_key: str = Field(..., env="SECRET_KEY")
    access_token_expires_minutes: int = Field(..., env="ACCESS_TOKEN_EXPIRES_MINUTES")
    refresh_token_expires_days: int = Field(..., env="REFRESH_TOKEN_EXPIRES_DAYS")
    frontend_base_url: str = Field(..., env="FRONTEND_BASE_URL")
    
    # Database (PostgreSQL)
    db_user: str = Field(..., env="DB_USER")
    db_password: str = Field(..., env="DB_PASSWORD")
    db_host: str = Field(..., env="DB_HOST")
    db_port: int = Field(..., env="DB_PORT")
    db_name: str = Field(..., env="DB_NAME")
    
    # Email settings
    enable_email: bool = Field(False, env="ENABLE_EMAIL")
    smtp_server: str = Field("smtp.office365.com", env="SMTP_SERVER")
    smtp_port: int = Field(587, env="SMTP_PORT")
    smtp_username: Optional[str] = Field(None, env="SMTP_USERNAME")
    smtp_password: Optional[str] = Field(None, env="SMTP_PASSWORD")
    from_email: Optional[str] = Field(None, env="FROM_EMAIL")
    
    # Celery & RabbitMQ
    celery_broker_url: str = Field("amqp://guest:guest@localhost:5672//", env="CELERY_BROKER_URL")
    celery_result_backend: str = Field("rpc://", env="CELERY_RESULT_BACKEND")
    # Celery execution settings
    celery_task_time_limit: int = Field(300, env="CELERY_TASK_TIME_LIMIT")
    celery_task_soft_time_limit: int = Field(240, env="CELERY_TASK_SOFT_TIME_LIMIT")
    celery_broker_heartbeat: int = Field(300, env="CELERY_BROKER_HEARTBEAT")
    celery_broker_connection_timeout: int = Field(30, env="CELERY_BROKER_CONNECTION_TIMEOUT")
    celery_worker_prefetch_multiplier: int = Field(1, env="CELERY_WORKER_PREFETCH_MULTIPLIER")
    process_document_retry_countdown_seconds: int = Field(
        30, env="PROCESS_DOCUMENT_RETRY_COUNTDOWN_SECONDS"
    )
    # Highlight task retry settings
    highlight_retry_countdown: int = Field(5, env="HIGHLIGHT_RETRY_COUNTDOWN")        # Seconds to wait before retry attempt
    highlight_default_retry_delay: int = Field(15, env="HIGHLIGHT_DEFAULT_RETRY_DELAY")  # Celery default_retry_delay safety-net
    # Vector Database (Milvus/Qdrant/etc)
    vector_db_type: str = Field("milvus", env="VECTOR_DB_TYPE")  # milvus, qdrant, pgvector
    vector_db_host: str = Field("localhost", env="VECTOR_DB_HOST")
    vector_db_port: int = Field(19530, env="VECTOR_DB_PORT")
    vector_db_collection: str = Field("documents", env="VECTOR_DB_COLLECTION")
    
    # OCR Settings
    ocr_provider: str = Field("tesseract", env="OCR_PROVIDER")  # tesseract, paddle, paddle_vl, paddle_vl_tesseract
    ocr_language: str = Field("eng", env="OCR_LANGUAGE")

    # Bbox granularity emitted by the paddle pipeline text extractor.
    #   "word" -> per-word entries (PP-OCRv5 return_word_box=True), tight
    #             horizontal bbox per word; preferred for highlighting.
    #   "line" -> per-line entries (legacy); kept as a kill-switch.
    ocr_bbox_granularity: str = Field("word", env="OCR_BBOX_GRANULARITY")
    
    # OCR Performance Tuning
    ocr_omp_thread_limit: int = Field(1, env="OCR_OMP_THREAD_LIMIT")
    ocr_max_workers: int = Field(8, env="OCR_MAX_WORKERS")
    ocr_dpi: int = Field(300, env="OCR_DPI")

    # PaddleOCR settings (CPU layout detection + vLLM VL model)
    paddle_ocr_vllm_url: Optional[str] = Field(None, env="PADDLE_OCR_VLLM_URL")
    paddle_ocr_model: str = Field("PaddleOCR-VL-1.5", env="PADDLE_OCR_MODEL")
    paddle_ocr_vllm_concurrency: int = Field(8, env="PADDLE_OCR_VLLM_CONCURRENCY")

    # LLM context/batch tuning (sized for model's context window)
    llm_max_input_tokens: int = Field(32000, env="LLM_MAX_INPUT_TOKENS")
    llm_max_output_tokens: int = Field(8000, env="LLM_MAX_OUTPUT_TOKENS")
    llm_max_context_length: int = Field(12000, env="LLM_MAX_CONTEXT_LENGTH")
    llm_pages_per_batch: int = Field(5, env="LLM_PAGES_PER_BATCH")

    # Quality-based VL fallback: if a layout-classified text region's mean
    # PP-OCRv5 confidence is below this threshold (0-100), the region is
    # re-routed to PaddleOCR-VL. Set to 0 to disable. Default 70 = trip on
    # bottom-quartile pages while leaving clean documents on the fast path.
    ocr_v5_text_fallback_threshold: int = Field(70, env="OCR_V5_TEXT_FALLBACK_THRESHOLD")
    ocr_paddle_parallel_pages: int = Field(1, env="OCR_PADDLE_PARALLEL_PAGES")  # Pages to OCR in parallel (1=sequential)

    # OCR Quality Gate
    # Gate fails if avg doc confidence < threshold OR > max_low_page_ratio pages are below threshold
    ocr_quality_confidence_threshold: float = Field(60.0, env="OCR_QUALITY_CONFIDENCE_THRESHOLD")
    ocr_quality_max_low_page_ratio: float = Field(0.4, env="OCR_QUALITY_MAX_LOW_PAGE_RATIO")

    # PaddleOCR Settings (only used when OCR_PROVIDER=paddle)
    paddle_det_thresh: float = Field(0.3, env="PADDLE_DET_THRESH")
    paddle_det_box_thresh: float = Field(0.65, env="PADDLE_DET_BOX_THRESH")
    paddle_det_unclip_ratio: float = Field(1.4, env="PADDLE_DET_UNCLIP_RATIO")
    paddle_rec_score_thresh: float = Field(0.0, env="PADDLE_REC_SCORE_THRESH")
    paddle_confidence_filter: float = Field(0.6, env="PADDLE_CONFIDENCE_FILTER")
    
    # Florence OCR API Settings
    florence_api_url: Optional[str] = Field(None, env="FLORENCE_API_URL")
    florence_model_name: Optional[str] = Field("florence2_base_multimodal", env="FLORENCE_MODEL_NAME")
    florence_timeout: int = Field(60, env="FLORENCE_TIMEOUT")

    # PaddleOCR VL 1.5 Settings (only used when OCR_PROVIDER=paddle_vl)
    vl_api_url: str = Field("http://vllm-2.180medical-ai.local/v1", env="VL_API_URL")
    vl_model_name: str = Field("PaddleOCR-VL-1.5-0.9B", env="VL_MODEL_NAME")
    vl_api_key: str = Field("EMPTY", env="VL_API_KEY")
    vl_max_tokens: int = Field(16384, env="VL_MAX_TOKENS")
    vl_parallel_pages: int = Field(1, env="VL_PARALLEL_PAGES")
    
    # Redis
    redis_host: Optional[str] = Field(None, env="REDIS_HOST")
    redis_password: Optional[str] = Field(None, env="REDIS_PASSWORD")

    # RabbitMQ (optional – informational)
    rabbitmq_host: Optional[str] = Field(None, env="RABBITMQ_HOST")
    rabbitmq_user: Optional[str] = Field(None, env="RABBITMQ_USER")
    rabbitmq_pass: Optional[str] = Field(None, env="RABBITMQ_PASS")
    rabbitmq_port: Optional[int] = Field(None, env="RABBITMQ_PORT")

    # LLM Settings
    llm_provider: str = Field("ollama", env="LLM_PROVIDER")  # openai, anthropic, ollama
    llm_api_key: Optional[str] = Field(None, env="LLM_API_KEY")
    llm_model: str = Field("llama3:latest", env="LLM_MODEL")
    llm_temperature: float = Field(0.0, env="LLM_TEMPERATURE")
    llm_base_url: Optional[str] = Field("http://164.52.202.190:11434", env="LLM_BASE_URL")  # For Ollama or custom endpoints
    prompt_version: str = Field("v2", env="PROMPT_VERSION")

    # Doc-classify LLM tuning — override via env if needed
    # DOC_CLASSIFY_MAX_TOKENS must be >= 4000 for reasoning models that emit
    # chain-of-thought tokens before JSON output (too low → content=None).
    doc_classify_max_tokens: int = Field(4000, env="DOC_CLASSIFY_MAX_TOKENS")
    doc_classify_temperature: float = Field(0.0, env="DOC_CLASSIFY_TEMPERATURE")

    # Doc-classify prompt versioning — separate from PROMPT_VERSION (default flow).
    # Allowed values: dc1, dc2, dc3, …  (must be registered in DocClassifyPromptRegistry)
    # Default: dc1 (initial version — same prompt previously hardcoded in doc_classify_service.py)
    doc_classify_prompt_version: str = Field("dc1", env="DOC_CLASSIFY_PROMPT_VERSION")

    # Signature Detection Settings (Stage 2 — visual scan)
    signature_detection_vision_base_url: str = Field(
        "http://localhost:8001/v1", env="SIGNATURE_DETECTION_VISION_BASE_URL"
    )
    signature_detection_vision_api_key: str = Field(
        "not-required", env="SIGNATURE_DETECTION_VISION_API_KEY"
    )
    signature_detection_vision_model: str = Field(
        "Qwen/Qwen3-VL-30B-A3B-Instruct", env="SIGNATURE_DETECTION_VISION_MODEL"
    )
    signature_detection_max_concurrent_pages: int = Field(
        3, env="SIGNATURE_DETECTION_MAX_CONCURRENT_PAGES"
    )
    signature_detection_min_confidence: float = Field(
        0.75, env="SIGNATURE_DETECTION_MIN_CONFIDENCE"
    )
    signature_detection_prompt_version: str = Field(
        "sd1", env="SIGNATURE_DETECTION_PROMPT_VERSION"
    )
    signature_detection_max_pages: int = Field(
        0, env="SIGNATURE_DETECTION_MAX_PAGES"
    )

    
    # Storage
    storage_type: str = Field("local", env="STORAGE_TYPE")  # local, s3, azure
    storage_path: str = Field("documents", env="STORAGE_PATH")
    s3_bucket: Optional[str] = Field(None, env="S3_BUCKET")
    s3_region: Optional[str] = Field(None, env="S3_REGION")
    
    # External File Access
    external_files_base_path: str = Field("/mnt/external_files", env="EXTERNAL_FILES_BASE_PATH")
    
    # File Processing
    max_file_size_mb: int = Field(20, env="MAX_FILE_SIZE_MB")
    max_files_per_upload: int = Field(10, env="MAX_FILES_PER_UPLOAD")
    supported_file_types: list = [".pdf", ".png", ".jpg", ".jpeg"]
    enable_multi_template_combined_output: bool = Field(
        True, env="ENABLE_MULTI_TEMPLATE_COMBINED_OUTPUT"
    )

    # Observability / Langfuse
    langfuse_public_key: Optional[str] = Field(None, env="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: Optional[str] = Field(None, env="LANGFUSE_SECRET_KEY")
    langfuse_base_url: str = Field("https://us.cloud.langfuse.com", env="LANGFUSE_BASE_URL")
    langfuse_ttl_days: int = Field(90, env="LANGFUSE_TTL_DAYS")
    
    # Agent Settings
    enable_ocr_agent: bool = Field(True, env="ENABLE_OCR_AGENT")
    enable_ner_agent: bool = Field(True, env="ENABLE_NER_AGENT")
    enable_mapping_agent: bool = Field(True, env="ENABLE_MAPPING_AGENT")
    enable_rule_agent: bool = Field(True, env="ENABLE_RULE_AGENT")
    enable_evidence_agent: bool = Field(True, env="ENABLE_EVIDENCE_AGENT")  # NEW: Evidence-based highlighting
    
    # AIDA Integration Settings
    aida_base_url: str = Field("https://aida.example.com", env="AIDA_BASE_URL")
    aida_auth_username: str = Field("user@example.com", env="AIDA_AUTH_USERNAME")
    aida_auth_password: str = Field(..., env="AIDA_AUTH_PASSWORD")
    aida_verify_ssl: bool = Field(True, env="AIDA_VERIFY_SSL")  # Enable SSL verification by default for security
    aida_max_retries: int = Field(3, env="AIDA_MAX_RETRIES")
    aida_retry_delay: int = Field(2, env="AIDA_RETRY_DELAY")  # Initial delay in seconds
    aida_login_path: str = Field("/api/aida/auth/login", env="AIDA_LOGIN_PATH")
    aida_document_status_path: str = Field("/api/aida/documentStatus", env="AIDA_DOCUMENT_STATUS_PATH")
    aida_process_report_path: str = Field("/api/aida/processReport", env="AIDA_PROCESS_REPORT_PATH")
    aida_template_sync_path: str = Field("/api/aida/templates/sync", env="AIDA_TEMPLATE_SYNC_PATH")
    
    # Authentik OIDC SSO Settings
    auth_mode: str = Field("local", env="AUTH_MODE")  # local or authentik
    authentik_issuer_url: Optional[str] = Field(None, env="AUTHENTIK_ISSUER_URL")
    authentik_client_id: Optional[str] = Field(None, env="AUTHENTIK_CLIENT_ID")
    authentik_client_secret: Optional[str] = Field(None, env="AUTHENTIK_CLIENT_SECRET")
    app_base_url: str = Field("http://127.0.0.1:8000", env="APP_BASE_URL")
    ad_login_domain: str = Field("180MEDICAL", env="AD_LOGIN_DOMAIN")
    aida_allowed_domains: str = Field("180MEDICAL", env="AIDA_ALLOWED_DOMAINS")
    
    # Transaction Reconciliation Settings
    transaction_reconciliation_check_interval_minutes: int = Field(5, env="TRANSACTION_RECONCILIATION_CHECK_INTERVAL_MINUTES")
    transaction_reconciliation_window_minutes: int = Field(5, env="TRANSACTION_RECONCILIATION_WINDOW_MINUTES")

    # Extraction retention cleanup
    extraction_retention_days: Optional[int] = Field(None, env="EXTRACTION_RETENTION_DAYS")
    
    # MedTrack2 (MT2) Integration Settings - REMOVED
    
    @property
    def database_url(self) -> str:
        """PostgreSQL database URL"""
        return (
            f"postgresql+asyncpg://{self.db_user}:"
            f"{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}"
        )
    
    @property
    def max_file_size_bytes(self) -> int:
        """Max file size in bytes"""
        return self.max_file_size_mb * 1024 * 1024

    @field_validator("extraction_retention_days", mode="before")
    @classmethod
    def _validate_extraction_retention_window(cls, value: Any) -> Optional[int]:
        return _coerce_optional_int(value)
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"


settings = Settings()
