"""
Llama Service for interacting with Ollama API (llama3 model)
"""
import json
import logging
import os
import time
from typing import Dict, List, Optional, Any
import httpx
from app.core.config import settings
from app.utils.json_response import extract_json_text
from app.services.observability import observability, current_trace_context

logger = logging.getLogger(__name__)

# Context + token limits — env-driven (LLM_MAX_CONTEXT_LENGTH, LLM_MAX_INPUT_TOKENS,
# LLM_MAX_OUTPUT_TOKENS). Sized for openai/gpt-oss-120b (131K context window).
from app.core.config import settings as _settings
MAX_CONTEXT_LENGTH = _settings.llm_max_context_length   # was 5000 hardcoded
CONTEXT_TRUNCATION_SUFFIX = "..."  # Suffix when truncating
MAX_INPUT_TOKENS  = _settings.llm_max_input_tokens      # was 120000 hardcoded
MAX_OUTPUT_TOKENS = _settings.llm_max_output_tokens     # was 8000 hardcoded


def estimate_tokens(text: str) -> int:
    """
    Estimate token count from text.
    Rule of thumb: 1 token approx 4 characters for English medical text
    
    Args:
        text: Input text
        
    Returns:
        Estimated token count
    """
    return len(text) // 4


class LlamaService:
    """Service for interacting with llama3 via Ollama API"""
    
    def __init__(
        self,
        base_url: str = None,
        model: str = None,
        timeout: int = 600  # 10 minutes for long extractions
    ):
        """
        Initialize Llama service
        
        Args:
            base_url: Ollama API base URL
            model: Model name to use
            timeout: Request timeout in seconds
        """
        self.base_url = base_url or settings.llm_base_url or "http://164.52.202.190:11434"
        self.model = model or settings.llm_model or "llama3:latest"
        self.timeout = timeout
        self.generate_url = f"{self.base_url}/api/generate"
        
        logger.info(f"Llama service initialized: {self.base_url} using {self.model}")
    
    def get_provider_name(self) -> str:
        """Returns the provider name for the service."""
        return "llama"
    
    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.1,  # Low temperature for consistent extraction
        max_tokens: int = 4096,      # High limit to prevent JSON truncation
        reference_output: Optional[str] = None  # Optional reference for evaluation
    ) -> str:
        """
        Generate text using llama3 with Langfuse tracking
        
        Args:
            prompt: User prompt
            system_prompt: Optional system prompt
            temperature: Sampling temperature (0.0-1.0)
            max_tokens: Maximum tokens to generate
            reference_output: Optional reference text for BLEU/ROUGE evaluation
            
        Returns:
            Generated text
            
        Raises:
            Exception: If API call fails
        """
        # Start Langfuse tracing for this LLM call with comprehensive input/output logging
        trace_id = observability.get_current_trace_id()
        session_id = observability.get_session_context()
        span = None
        
        if observability.client:
            try:
                lf_trace = current_trace_context.get()
                gen_kwargs = dict(
                    name=f"{self.__class__.__name__.lower()}_generation",
                    model=self.model,
                    input={
                        "prompt": prompt,  # Full prompt for complete tracing
                        "system_prompt": system_prompt,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "model": self.model
                    },
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id,
                        "component": self.__class__.__name__.lower(),
                        "model": self.model,
                        "provider": self.get_provider_name(),
                        "base_url": self.base_url,
                        "timeout": self.timeout,
                        "type": "llm_call",
                        "prompt_length": len(prompt),
                        "prompt_preview": prompt[:1000] + "..." if len(prompt) > 1000 else prompt,
                        "temperature": temperature,
                        "max_tokens": max_tokens
                    }
                )

                if lf_trace is not None:
                    span = lf_trace.generation(**gen_kwargs)
                else:
                    gen_kwargs["session_id"] = session_id
                    standalone_trace = observability.client.trace(
                        name=f"{self.get_provider_name()}_standalone", 
                        session_id=session_id
                    )
                    span = standalone_trace.generation(**gen_kwargs)
                
                # Log comprehensive LLM interaction details
                logger.info("=== LLM CALL START ===")
                logger.info(f"Trace ID: {trace_id}")
                logger.info(f"Session ID: {session_id}")
                logger.info(f"Model: {self.model}")
                logger.info(f"Prompt Length: {len(prompt)} characters")
                logger.info("=====================")
                
            except Exception as e:
                logger.warning(f"Failed to start Langfuse tracing: {e}")
        
        start_time = time.time()
        try:
            # Prepare payload
            payload = {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": temperature,
                    "num_predict": max_tokens,
                }
            }
            
            if system_prompt:
                payload["system"] = system_prompt
            
            # Make API call
            logger.info(f"Calling LLM API with {len(prompt)} char prompt...")
            
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.generate_url,
                    json=payload
                )
                
                response.raise_for_status()
                result = response.json()
                
                response_text = result.get('response', '')
                if response_text is None:
                    logger.warning("Received None response from LLM")
                    raise Exception("LLM returned None response")
                generated_text = response_text.strip()
                
                # Get token counts from Ollama response
                prompt_tokens = result.get('prompt_eval_count', 0)
                response_tokens = result.get('eval_count', 0)
                total_tokens = prompt_tokens + response_tokens
                
                # LOGGING: Comprehensive details for debugging
                logger.info("--- LLM INTERACTION END ---")
                logger.info(f"Tokens: {prompt_tokens} (input) + {response_tokens} (output) = {total_tokens} (total)")
                
                # Update Langfuse span with results and evaluation
                if span and observability.client:
                    try:
                        # Use standardized scoring from observability service
                        # This handles BLEU, ROUGE, and metadata updates
                        observability.update_llm_call_scores(
                            span=span,
                            component=self.__class__.__name__.lower(),
                            input_text=prompt,
                            output_text=generated_text,
                            reference_output=reference_output
                        )
                        
                        # Update additional token metadata
                        span.update(
                            usage={
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": response_tokens,
                                "total_tokens": total_tokens
                            },
                            metadata={
                                "success": True,
                                "duration_ms": int((time.time() - start_time) * 1000)
                            }
                        )
                        
                        # Record token usage scores for dashboard metrics
                        if trace_id:
                            observability.client.score(trace_id=trace_id, name="llm_prompt_tokens", value=prompt_tokens)
                            observability.client.score(trace_id=trace_id, name="llm_response_tokens", value=response_tokens)
                            observability.client.score(trace_id=trace_id, name="llm_total_tokens", value=total_tokens)
                        
                    except Exception as e:
                        logger.warning(f"Failed to update Langfuse span: {e}")
                
                return generated_text

                
        except httpx.TimeoutException:
            logger.error("Ollama API timeout")
            if span:
                try:
                    span.update(output={"error": "timeout", "success": False})
                except Exception as e:
                    logger.warning(f"Failed to update Langfuse span with timeout error: {e}")
            raise Exception("LLM generation timed out")
        except httpx.HTTPError as e:
            logger.error(f"Ollama API HTTP error: {str(e)}")
            if span:
                try:
                    span.update(output={"error": str(e), "success": False})
                except Exception as span_error:
                    logger.warning(f"Failed to update Langfuse span with HTTP error: {span_error}")
            raise Exception(f"LLM API error: {str(e)}")
        except Exception as e:
            logger.error(f"Ollama API error: {str(e)}")
            if span:
                try:
                    span.update(output={"error": str(e), "success": False})
                except Exception as span_error:
                    logger.warning(f"Failed to update Langfuse span with error: {span_error}")
            raise
        finally:
            # End Langfuse span
            if span:
                try:
                    span.end()
                except Exception as e:
                    logger.warning(f"Failed to end Langfuse span: {e}")
    
    async def extract_structured_data(
        self,
        text: str,
        template: Dict[str, str],
        field_descriptions: Dict[str, str]
    ) -> Dict[str, str]:
        """
        Extract structured data from text using template
        
        Args:
            text: Text to extract from
            template: Template structure (field names with empty values)
            field_descriptions: Descriptions of what each field means
            
        Returns:
            Filled template with extracted values
        """
        logger.info(f"Mapping Agent: Using model {self.model} for field extraction")
        
        # Build field description text
        field_desc_text = "\n".join([
            f"  - {field}: {desc}"
            for field, desc in field_descriptions.items()
        ])
        
        prompt = f"""You are an expert medical data extraction assistant specializing in current clinical documentation for catheterization patients.

Your task is to extract ONLY CURRENT, ACTIVE information from medical documents. Do NOT extract past medical history or resolved conditions.

Template to fill:
{json.dumps(template, indent=2)}

Field descriptions (what each field means):
{field_desc_text}

CRITICAL EXTRACTION PRINCIPLES:

1. TEMPORAL REASONING - Distinguish Current from Past:
   
   Extract information that describes the PRESENT state:
   - Current diagnoses, active conditions
   - Ongoing treatments and current plans
   - Present symptoms and current catheterization regimen
   
   Skip information that describes the PAST state:
   - Historical diagnoses that are resolved or no longer active
   - Previous treatments that have been discontinued
   - Past symptoms that are no longer present
   
   Use medical documentation context to identify temporal status.
   Consider verb tenses, section placement, and clinical narrative flow.

2. SECTION HIERARCHY - Clinical Documentation Structure:
   
   Prioritize information from sections indicating current status:
   - Assessment and Plan (highest priority for current status)
   - Chief Complaint and Present Illness
   - Current Medications and Active Problem List
   - Impression and Current Diagnosis
   
   Be cautious with sections describing history:
   - Past Medical History contains historical information
   - Review of Systems may include both current and historical data
   - Social/Family History typically not relevant for current catheterization
   
   When information conflicts between sections, prefer the most recent clinical assessment.

3. NEGATION AWARENESS - Clinical Denials and Rule-Outs:
   
   Do NOT extract information that is:
   - Explicitly denied by patient or clinician
   - Ruled out diagnostically
   - Stated as absent or not present
   
   Extract information that is:
   - Confirmed or diagnosed
   - Actively being treated
   - Positively identified in clinical assessment

4. FIELD-SPECIFIC REASONING:

   For DIAGNOSIS field (if present in template):
   - Extract CURRENT active urinary/catheterization-related diagnoses
   - Focus on conditions actively requiring catheterization
   - Include: Urinary retention, incontinence, neurogenic bladder, BPH, difficulty voiding
   - Exclude: Resolved conditions, ruled-out diagnoses, non-urinary conditions
   - Use clinical judgment: Is this diagnosis currently active and relevant to catheterization?
   
   For FREQUENCY field (if present in template):
   - Extract CURRENT catheterization schedule
   - Distinguish catheterization frequency from medication frequency by context
   - If schedule has changed, extract the CURRENT/most recent schedule
   - Look for frequency mentioned in context of catheterization, not medications
   
   For PERMANENCY field (if present in template):
   - Extract duration expectations for CURRENT catheterization need
   - Look for indicators that condition is chronic, ongoing, or long-term
   - Duration should relate to current urinary condition, not other health issues
   
   For COUDE JUSTIFICATION field (if present in template):
   - Extract if patient CURRENTLY uses coude catheter AND there is evidence straight catheter was inadequate
   - Both requirements must be present in current clinical context

5. CHANGE DETECTION - Handle Treatment Modifications:
   
   When treatment changes are documented:
   - Extract the NEW/CURRENT value, not the previous value
   - Example: "Changed from TID to BID" -> Extract "BID"
   - Example: "Discontinued retention diagnosis, now normal voiding" -> Extract nothing (no active retention)

Medical document text:
{text}

EXTRACTION INSTRUCTIONS:

1. Read the entire document to understand the clinical narrative and temporal context
2. Use your medical knowledge to identify current vs historical information
3. Apply section hierarchy: Prioritize Assessment/Plan over Past Medical History
4. Extract ONLY the fields present in the template
5. For each field, extract ONLY current, active, confirmed information
6. Use field-specific reasoning above for each field type
7. If a diagnosis/condition is negated or historical, do not extract it
8. If treatment has changed, extract the current treatment only
9. Distinguish between catheterization frequency and medication frequency using context
10. If information for a field is not found, is historical only, or is negated, leave as empty string ""
11. Return ONLY valid JSON matching the exact template structure
12. Do not add fields not in the template
13. Do not change field names

Output (JSON only):"""

        try:
            response = await self.generate(
                prompt=prompt,
                temperature=0.1,  # Very low for consistent extraction
            )
            
            # Parse JSON response
            response = extract_json_text(response)
            extracted_data = json.loads(response)
            
            # Validate structure matches template
            for key in template.keys():
                if key not in extracted_data:
                    extracted_data[key] = ""
            
            return extracted_data
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM JSON response: {str(e)}")
            logger.error(f"Response was: {response[:500]}")
            # Return empty template on parse error
            return template.copy()
        except Exception as e:
            logger.error(f"Extraction failed: {str(e)}")
            raise
    
    async def extract_with_context(
        self,
        template: Dict[str, str],
        new_pages_text: str,
        current_json: Dict[str, str],
        cumulative_context: str,
        current_page_range: str,
        total_pages: int,
        original_template: Dict[str, Any] = None,  # NEW: Original template structure
        template_context: str = "",  # NEW: Template context
        prompt_version: str = None,  # Optional per-document prompt override
    ) -> Dict:
        """
        Phase 1: Extract with context carryforward
        
        Designed for llama3-med42-8b medical model
        
        Args:
            template: Template structure (field names with empty values) - DEPRECATED for v2.2
            new_pages_text: OCR text from current batch (3 pages)
            current_json: JSON from previous batches (cumulative)
            original_template: Original category structure from DB (NEW for v2.2)
            template_context: Template-level context (NEW for v2.2)
        Returns:
        {
            "updated_json": {...},  # Updated cumulative JSON
            "context": "..."       # Updated context summary (max 400 words for v2.6)
        }
        """
        logger.info(f"Phase 1 Mapping Agent: Processing pages {current_page_range} of {total_pages} total")
        logger.info(f"Using medical model: {self.model}")
        
        # Build context section
        context_section = ""
        
        # For v2.2: Filter current_json to show only categories (not parameters)
        display_json = current_json
        if original_template and template_context:
            # V2.2 mode: Show only category names to LLM
            category_names = set(original_template.keys())
            display_json = {k: v for k, v in current_json.items() if k in category_names}
            logger.info(f"V2.2: Filtered current_json to show only {len(display_json)} categories (hiding {len(current_json) - len(display_json)} parameter fields)")
        
        if cumulative_context:
            context_section = f"""
CONTEXT FROM PREVIOUS PAGES:
{cumulative_context}

CURRENT STATE OF CUMULATIVE JSON:
{json.dumps(display_json, indent=2)}
"""
        else:
            context_section = """
CONTEXT FROM PREVIOUS PAGES:
(None - this is the first batch)

CURRENT STATE OF CUMULATIVE JSON:
(Empty - no data extracted yet)
"""
        
        # Use professional medical extraction prompt with dynamic reasoning
        from app.services.medical_extraction_prompts import get_medical_extraction_prompt
        
        # For v2.2+: Pass original template structure and construct prompt even if template_context is empty
        if original_template:
            prompt = get_medical_extraction_prompt(
                template=original_template,  # Pass full category structure
                template_context=template_context or "",  # Pass template context
                new_pages_text=new_pages_text,
                context_section=context_section,
                current_page_range=current_page_range,
                total_pages=total_pages,
                prompt_version=prompt_version,
            )
        else:
            # Fallback for older prompt versions (v1, v2, v2.1)
            template_fields_text = ", ".join([f'"{field}"' for field in template.keys()])
            prompt = get_medical_extraction_prompt(
                template=template,
                new_pages_text=new_pages_text,
                context_section=context_section,
                template_fields_text=template_fields_text,
                current_page_range=current_page_range,
                total_pages=total_pages,
                prompt_version=prompt_version,
            )
        
        # NEW: Monitor token usage
        prompt_tokens = estimate_tokens(prompt)
        pages_tokens = estimate_tokens(new_pages_text)
        context_tokens = estimate_tokens(cumulative_context) if cumulative_context else 0
        total_input_tokens = prompt_tokens + pages_tokens + context_tokens
        
        logger.info(f"Token usage estimate:")
        logger.info(f"  - Prompt template: {prompt_tokens:,} tokens")
        logger.info(f"  - Page content: {pages_tokens:,} tokens ({len(new_pages_text):,} chars)")
        logger.info(f"  - Context: {context_tokens:,} tokens")
        logger.info(f"  - Total input: {total_input_tokens:,} tokens (limit: {MAX_INPUT_TOKENS:,})")
        
        if total_input_tokens > MAX_INPUT_TOKENS:
            logger.warning(f"Input tokens ({total_input_tokens:,}) exceeds recommended limit ({MAX_INPUT_TOKENS:,})!")
            logger.warning(f"Model may truncate or fail. Consider reducing batch size.")
        
        try:
            response = await self.generate(
                prompt=prompt,
                temperature=0.1,  # Low for consistency
                max_tokens=MAX_OUTPUT_TOKENS  # NEW: Limit output length
            )
            
            # Parse JSON response
            response = extract_json_text(response)
            result = json.loads(response)
            
            # Validate structure
            if "updated_json" not in result:
                logger.error("LLM response missing 'updated_json'")
                result["updated_json"] = current_json.copy()
            
            if "context" not in result:
                logger.error("LLM response missing 'context'")
                result["context"] = cumulative_context
            
            # NEW: Validate source_notes field (required for temporal tracking)
            if "source_notes" not in result:
                logger.warning("LLM response missing 'source_notes' - initializing empty (temporal tracking disabled for this batch)")
                result["source_notes"] = {}
            
            # Validate source_notes structure
            if not isinstance(result["source_notes"], dict):
                logger.error(f"Invalid source_notes format: {type(result['source_notes'])} - expected dict")
                result["source_notes"] = {}
            else:
                # NEW: Fix common LLM error - source_notes with values but no field names as keys
                # Example bad format: {"Assessment & Plan, page 3"} instead of {"Field": "Assessment & Plan, page 3"}
                fixed_source_notes = {}
                for key, value in result["source_notes"].items():
                    # Check if this looks like a malformed entry (key is a source location, not a field name)
                    if "page" in key.lower() and key not in template.keys():
                        # LLM put source location as key instead of field name
                        logger.warning(f"Malformed source_note detected: '{key}' - discarding (should be field name, not source)")
                        continue
                    elif key in template.keys():
                        # Valid: key is a field name from template
                        fixed_source_notes[key] = value
                    else:
                        # Key is not in template - could be typo or error
                        logger.warning(f"source_note key '{key}' not in template - keeping as-is")
                        fixed_source_notes[key] = value
                
                result["source_notes"] = fixed_source_notes
            
            # Validate evidence field for prompt versions that emit category evidence.
            # Fallback is always dv1 for consistency with selector routing defaults.
            effective_prompt_version = (prompt_version or os.getenv("PROMPT_VERSION", "dv1")).lower().strip()
            supported_evidence_versions = ("v2.5", "v2.6", "v2.7", "dv1")
            if effective_prompt_version not in supported_evidence_versions:
                logger.warning(
                    f"[LLM_SERVICE] Unsupported prompt version '{effective_prompt_version}' for evidence validation. "
                    f"Falling back to 'dv1'."
                )
                effective_prompt_version = "dv1"
            if effective_prompt_version in supported_evidence_versions:
                if "evidence" not in result:
                    logger.warning(f"[LLM_SERVICE] {effective_prompt_version} response missing 'evidence' field - initializing empty")
                    result["evidence"] = {}
                elif not isinstance(result["evidence"], dict):
                    logger.error(f"[LLM_SERVICE] {effective_prompt_version} evidence field is not a dict: {type(result['evidence'])} - resetting to empty")
                    result["evidence"] = {}
                else:
                    # Validate each evidence category
                    validated_evidence = {}
                    for category, items in result["evidence"].items():
                        if not isinstance(items, list):
                            logger.warning(f"[LLM_SERVICE] Evidence for '{category}' is not a list: {type(items)} - wrapping in list")
                            items = [items] if items else []
                        
                        valid_items = []
                        for item in items:
                            if not isinstance(item, dict):
                                logger.warning(f"[LLM_SERVICE] Evidence item for '{category}' is not a dict - skipping")
                                continue
                            # Ensure required fields exist
                            if "evidence_text" not in item:
                                logger.warning(f"[LLM_SERVICE] Evidence item for '{category}' missing 'evidence_text' - skipping")
                                continue
                            if "page_number" not in item:
                                logger.warning(f"[LLM_SERVICE] Evidence item for '{category}' missing 'page_number' - defaulting to 1")
                                item["page_number"] = 1
                            if "value" not in item:
                                logger.warning(f"[LLM_SERVICE] Evidence item for '{category}' missing 'value' field - LLM did not provide value-to-evidence mapping")
                            valid_items.append(item)
                        
                        if valid_items:
                            validated_evidence[category] = valid_items
                    
                    result["evidence"] = validated_evidence
                    logger.info(f"[LLM_SERVICE] v2.5 evidence validated: {len(validated_evidence)} categories with evidence")
                    # Debug: Log evidence fields to verify 'value' presence from LLM
                    for cat, ev_items in validated_evidence.items():
                        for i, ev in enumerate(ev_items):
                            has_value = "value" in ev
                            val_preview = str(ev.get("value", ""))[:50] if has_value else "MISSING"
                            logger.info(f"[LLM_SERVICE]   Evidence '{cat}'[{i}]: value={'YES' if has_value else 'NO'}({val_preview}), page={ev.get('page_number')}")
            
            # NEW: Scrub placeholders from updated_json
            # This is a fail-safe against LLM hallucinations
            forbidden_values = {
                "john doe", "jane doe", "01/01/1950", "123456", "12345", "00000", 
                "name", "dob", "record id", "unknown", "n/a", "not specified"
            }
            
            for field, value in result["updated_json"].items():
                if isinstance(value, str) and value.lower().strip() in forbidden_values:
                    logger.warning(f"Scrubbed placeholder value '{value}' from field '{field}'")
                    result["updated_json"][field] = ""
            
            # Ensure all template fields exist in updated_json
            for field in template.keys():
                if field not in result["updated_json"]:
                    result["updated_json"][field] = ""
            
            # Limit context size
            if len(result["context"]) > MAX_CONTEXT_LENGTH:
                logger.warning(f"Context too long ({len(result['context'])} chars), truncating...")
                truncate_length = MAX_CONTEXT_LENGTH - len(CONTEXT_TRUNCATION_SUFFIX)
                result["context"] = result["context"][:truncate_length] + CONTEXT_TRUNCATION_SUFFIX

            logger.info(f"Batch {current_page_range} processed successfully")
            logger.info(f"Context length: {len(result['context'])} characters")

            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse context-aware extraction JSON: {str(e)}")
            logger.error(f"Response was: {response[:500]}")
            # Fallback: keep current state
            return {
                "updated_json": current_json.copy(),
                "context": cumulative_context,
                "source_notes": {}  # NEW: Ensure field always exists
            }
        except Exception as e:
            logger.error(f"Context-aware extraction failed: {str(e)}")
            raise
    
    async def merge_batch_results(
        self,
        batch_results: List[Dict[str, str]],
        template: Dict[str, str]
    ) -> Dict[str, str]:
        """
        Intelligently merge multiple batch extraction results
        
        Args:
            batch_results: List of batch extraction results
            template: Template structure
            
        Returns:
            Merged result
        """
        logger.info(f"Merge Agent: Using model {self.model} for batch result merging")
        
        batches_text = "\n\n".join([
            f"Batch {i+1}:\n{json.dumps(batch, indent=2)}"
            for i, batch in enumerate(batch_results)
        ])
        prompt = f"""You are a medical information extraction and merging assistant specialized in clinical documentation.

You have multiple extraction results from different pages of the same medical document about Clean Intermittent Catheterization (CIC).

**Batch Extraction Results:**
{batches_text}

**Target Template Structure:**
{json.dumps(template, indent=2)}

**Merging Instructions:**
1. Combine information from all batches into a single coherent result
2. For fields appearing in multiple batches:
   - Prioritize the most complete and medically detailed value
   - If values are complementary (not conflicting), combine them
   - If values conflict, choose the most specific clinical information
3. For medical fields (Diagnosis, Catheter Type):
   - Preserve all relevant medical terminology
   - Remove exact duplicates only
   - Keep variations if they provide additional clinical context
4. For Patient Details:
   - Concatenate all relevant information
   - Organize chronologically or by clinical relevance if possible
5. For Frequency and Permanency:
   - Use the most specific value found
   - If multiple schedules exist, include all with context
6. For missing/empty fields:
   - If a field is empty string "" in all batches, keep it as empty string ""
   - If a field has a value in at least one batch, use that value
   - Do not use placeholder text like "Not specified" or "N/A"

**Critical Requirements:**
- Output ONLY valid JSON with no additional text, explanations, or markdown
- Match the exact template structure provided
- Do not add fields not present in the template
- Do not invent or infer information not present in the batch results
- Use empty string "" for fields with no data (consistent with extraction agent)

**Output (JSON only):**
"""
        try:
            response = await self.generate(
                prompt=prompt,
                temperature=0.1,
            )
            
            # Parse JSON
            response = extract_json_text(response)
            merged_data = json.loads(response)
            
            # Validate structure
            for key in template.keys():
                if key not in merged_data:
                    merged_data[key] = ""
            
            # Clean up known typo fields (prevent duplicates)
            typo_fields = {
                'Diagonosis': 'Diagnosis',  # Common typo
                'Frequencey': 'Frequency',  # Common typo
                'Permanancy': 'Permanency',  # Common typo
            }
            
            for typo, correct in typo_fields.items():
                if typo in merged_data:
                    # If both typo and correct field exist, merge them
                    if correct in merged_data:
                        # Prefer correct field value if it's not empty
                        if not merged_data[correct] and merged_data[typo]:
                            merged_data[correct] = merged_data[typo]
                    else:
                        # Rename typo field to correct name
                        merged_data[correct] = merged_data[typo]
                    
                    # Remove typo field
                    del merged_data[typo]
                    logger.warning(f"Removed typo field '{typo}' (corrected to '{correct}')")
            
            return merged_data
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse merge JSON: {str(e)}")
            # Fallback: simple merge (last value wins)
            merged = template.copy()
            for batch in batch_results:
                for key, value in batch.items():
                    if value and value.strip():  # Only use non-empty values
                        merged[key] = value
            return merged
        except Exception as e:
            logger.error(f"Merge failed: {str(e)}")
            raise
    
    async def validate_extraction(
        self,
        extracted_data: Dict[str, str],
        original_text: str,
        template: Dict[str, str],
        field_descriptions: Dict[str, str]
    ) -> Dict[str, any]:
        """
        AI-powered validation of extracted data
        
        Args:
            extracted_data: The extracted JSON data
            original_text: Original OCR text from document
            template: Template structure
            field_descriptions: Field descriptions
            
        Returns:
            Validation result with quality score and field-level feedback
        """
        logger.info(f"Validation Agent: Using model {self.model} for extraction validation")
        # Build field description text
        field_desc_text = "\n".join([
            f"  - {field}: {desc}"
            for field, desc in field_descriptions.items()
        ])
        
        prompt = f"""You are a medical document validation expert.

Your task is to validate the quality of extracted medical data.

Extracted Data:
{json.dumps(extracted_data, indent=2)}

Field Descriptions:
{field_desc_text}

Original Document Text (for reference):
{original_text[:3000]}...

Validation Instructions:
1. For each field, check if the extracted value makes sense
2. Empty fields are OK - the document might not contain that information
3. Check if non-empty values semantically match their field description
4. Check if values appear to come from the original document text
5. Look for potential errors (e.g., medication frequency instead of catheterization frequency)

Validation Rules:
Empty field = "not_found" (acceptable, not an error)
Correct value = "valid"
Questionable value = "questionable"
Wrong value = "invalid"

Output ONLY valid JSON in this exact format:
{{
  "validation_passed": true/false,
  "quality_score": 85.0,
  "field_validations": {{
    "patient_id": {{
      "status": "valid",
      "confidence": 95.0,
      "reason": "Valid patient ID found"
    }},
    "diagnosis": {{
      "status": "valid",
      "confidence": 90.0,
      "reason": "Contains urinary condition"
    }},
    "permanency": {{
      "status": "not_found",
      "confidence": 0.0,
      "reason": "Field empty - document may not contain permanency information"
    }}
  }},
  "overall_assessment": "Brief summary",
  "suggestions": []
}}

Rules for quality_score:
- Calculate average confidence of fields with values (exclude not_found)
- Score 0-100 based on extraction quality, NOT completeness
- Empty fields do NOT lower the score

Rules for validation_passed:
- true if quality_score >= 70 AND no "invalid" fields
- false otherwise

Output (JSON only):"""

        try:
            response = await self.generate(
                prompt=prompt,
                temperature=0.1,
            )
            
            # Extract JSON from response
            response = extract_json_text(response)
            validation_result = json.loads(response)
            
            # Ensure required fields exist
            if "validation_passed" not in validation_result:
                validation_result["validation_passed"] = False
            if "quality_score" not in validation_result:
                validation_result["quality_score"] = 0.0
            if "field_validations" not in validation_result:
                validation_result["field_validations"] = {}
            if "overall_assessment" not in validation_result:
                validation_result["overall_assessment"] = "Validation completed"
            if "suggestions" not in validation_result:
                validation_result["suggestions"] = []
            
            return validation_result
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse validation JSON: {str(e)}")
            logger.error(f"Response was: {response[:500]}")
            # Fallback: basic validation
            filled_fields = sum(1 for v in extracted_data.values() if v and v.strip())
            total_fields = len(extracted_data)
            quality_score = (filled_fields / total_fields) * 100 if total_fields > 0 else 0
            
            return {
                "validation_passed": quality_score >= 50,
                "quality_score": quality_score,
                "field_validations": {},
                "overall_assessment": f"Fallback validation: {filled_fields}/{total_fields} fields extracted",
                "suggestions": ["AI validation failed, using basic completeness check"]
            }
        except Exception as e:
            logger.error(f"Validation failed: {str(e)}")
            raise



