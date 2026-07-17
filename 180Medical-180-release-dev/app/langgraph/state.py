from typing import TypedDict, List, Dict, Union

class WorkflowState(TypedDict):
    """
    State for document processing workflow - Phase 1: Context Carryforward
    Following LangGraph best practices with TypedDict
    """
    # Input
    file_path: str
    file_id: str
    template_id: int  # Template ID for v2.2 document_output format
    
    # Template configuration (dynamic based on template_id)
    template_config: Dict[str, str]  # Field structure: {field_name: ""}
    field_descriptions: Dict[str, str]  # Field descriptions for LLM prompts
    original_template_structure: Dict  # Original template from DB (for restructuring output)
    template_name: str  # Selected template name (for selector routing context)
    template_primary_context: str  # Selected template-level context (primary_medical_context)
    template_context: str  # Template-level context used by mapping agent
    template_cache_token: str  # Template freshness token for selector/cache invalidation

    
    # OCR results
    ocr_pages: List[Dict[str, Union[int, str, float]]]  # List of {page_number, text, confidence}
    total_pages: int
    
    # Batching (for iterative processing)
    current_batch_index: int  # Track which batch we're processing
    total_batches: int  # Total number of batches to process
    pages_per_batch: int  # Pages per batch (default: 3)
    
    # Phase 1: Cumulative extraction with context carryforward
    cumulative_json: Dict[str, str]  # Continuously updated JSON across batches
    cumulative_context: str  # Narrative context summary (max 400 words for v2.6)
    field_source_notes: Dict[str, str]  # Track extraction source for each field (e.g., {"Diagnosis": "Assessment page 12"})
    
    # Legacy fields (kept for compatibility, may be deprecated)
    batches: List[List[Dict[str, Union[int, str, float]]]]  # List of page batches
    batch_results: List[Dict[str, str]]  # List of extraction results per batch
    
    # Final result
    merged_result: Dict[str, str]
    
    # Validation
    validation_passed: bool
    validation_errors: List[str]
    
   # Metadata
    confidence_score: float
    processing_time: float
    
    # Error handling
    error: str
    ocr_quality_reason: str  # Set when error == "OCR_QUALITY_FAIL"; holds per-page detail string
    
    # v2.5: Scan agent results
    current_pages: List[int]  # Pages identified as current by scan agent
    scan_result: Dict  # Full scan agent output (dates, document_type, summary)
    cumulative_evidence: Dict[str, list]  # Evidence collected across batches {category: [evidence_items]}
    # Prompt selector (agentic prompt routing)
    selected_prompt_version: str  # Selected per-document prompt version (v2.7 or dv1)
    prompt_selection_reason: str  # Why the selector chose this version
    prompt_selection_confidence: float  # 0.0 - 1.0 confidence from selector
    prompt_selection_latency_ms: int  # Selector LLM latency for observability
    # Agent timings (seconds)
    agent_timings: Dict[str, float]
    # OCR reuse fields
    reuse_existing_ocr: bool
    existing_ocr_pages: List[Dict]
class OCRState(TypedDict):
    """
    State for OCR validation node
    """
    file_id: str
    ocr_valid: bool
    error: str
