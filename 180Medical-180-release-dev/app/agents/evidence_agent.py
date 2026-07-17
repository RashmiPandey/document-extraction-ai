"""
Evidence Extraction Agent
Identifies exact text evidence for each extracted field (for transparent highlighting)
"""
import logging
import json
import time
from typing import Dict, List, Any
from app.services.llm.factory import get_llm_service
from app.prompts.evidence_extraction_prompt import get_evidence_extraction_prompt_with_coordinates
from app.services.observability import observability

logger = logging.getLogger(__name__)


@observability.trace_agent_step("evidence_agent", tags=["evidence", "highlighting", "explainability"])
async def evidence_extraction_agent(
    extracted_json: Dict[str, Any],
    ocr_pages: List[Dict],
    template_fields: List[str],
    file_id: int = None
) -> Dict[str, Any]:
    """
    Evidence Extraction Agent - Identifies exact text evidence for extracted fields
    
    This agent takes the output from the mapping agent and asks the LLM to identify
    the EXACT TEXT from the document that was used as evidence for each extraction.
    This provides transparency and enables accurate, evidence-based highlighting.
    
    Args:
        extracted_json: Flat or nested JSON output from mapping agent
        ocr_pages: List of OCR page objects with page_number and text
        template_fields: List of field names from template
        file_id: Optional file ID for logging
        
    Returns:
        Dictionary with field evidence:
        {
            "field_evidence": [
                {
                    "field_name": "Frequency",
                    "extracted_value": "4 times per day",
                    "evidence_text": "Patient should catheterize 4 times per day...",
                    "page_number": 3,
                    "section_context": "Self-catheterization instructions",
                    "confidence": "high"
                }
            ],
            "processing_time_ms": 1234
        }
    """
    logger.info("=" * 60)
    logger.info("EVIDENCE EXTRACTION AGENT - Identifying text evidence")
    logger.info("=" * 60)
    
    if file_id:
        logger.info(f"Processing file ID: {file_id}")
    
    start_time = time.time()
    
    try:
        # Get LLM service (same as mapping agent)
        llm_service = get_llm_service()
        logger.info(f"Using LLM Provider: {llm_service.get_provider_name()}")
        
        # Generate evidence extraction prompt
        prompt = get_evidence_extraction_prompt_with_coordinates(
            extracted_json=extracted_json,
            ocr_pages=ocr_pages,
            template_fields=template_fields
        )
        
        logger.info(f"Evidence extraction prompt length: {len(prompt)} characters")
        logger.info(f"Processing {len(ocr_pages)} pages for evidence identification")
        
        # Call LLM
        response = await llm_service.generate(
            prompt=prompt,
            temperature=0.1,  # Low temperature for consistent, factual extraction
            max_tokens=4096   # Enough for evidence list
        )
        
        processing_time_ms = int((time.time() - start_time) * 1000)
        
        # Parse JSON response
        response = response.strip()
        
        # Robust JSON extraction: sequential approach
        # Step 1: Remove markdown fences safely (handles missing closing backticks)
        if "```json" in response:
            start = response.find("```json") + 7
            end = response.find("```", start)
            if end != -1:
                response = response[start:end].strip()
            else:
                response = response[start:].strip()
        elif "```" in response:
            start = response.find("```") + 3
            end = response.find("```", start)
            if end != -1:
                response = response[start:end].strip()
            else:
                response = response[start:].strip()
        
        # Step 2: Always extract JSON by braces (works even if markdown removal failed)
        first_brace = response.find("{")
        last_brace = response.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            response = response[first_brace:last_brace + 1].strip()
        else:
            logger.warning(f"No valid JSON in LLM response: {response[:200]}...")
            raise ValueError("LLM response does not contain valid JSON object")
        
        result = json.loads(response)
        
        # Validate structure
        if "field_evidence" not in result:
            logger.error("LLM response missing 'field_evidence' key")
            result = {"field_evidence": []}
        
        evidence_count = len(result.get("field_evidence", []))
        logger.info(f"Evidence extraction complete: {evidence_count} pieces of evidence identified")
        
        # Log evidence summary
        for evidence in result.get("field_evidence", []):
            field_name = evidence.get("field_name", "Unknown")
            page_num = evidence.get("page_number", "?")
            confidence = evidence.get("confidence", "?")
            logger.info(f"  - {field_name} (page {page_num}, confidence: {confidence})")
        
        # Add processing metadata
        result["processing_time_ms"] = processing_time_ms
        result["total_evidence_items"] = evidence_count
        
        logger.info(f"Evidence agent completed in {processing_time_ms}ms")
        
        return result
        
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse evidence extraction JSON: {str(e)}")
        logger.error(f"Response was: {response[:500]}")
        error_msg = f"JSON parse error: {str(e)}"
        
    except Exception as e:
        logger.error(f"Evidence extraction agent failed: {str(e)}")
        error_msg = str(e)
    
    # Common error response (DRY - avoids duplication)
    return {
        "field_evidence": [],
        "processing_time_ms": int((time.time() - start_time) * 1000),
        "total_evidence_items": 0,
        "error": error_msg
    }


def convert_evidence_to_highlight_coordinates(
    field_evidence: List[Dict],
    ocr_pages: List[Dict],
    highlight_service
) -> Dict[str, Any]:
    """
    Convert evidence text to exact highlight coordinates using fuzzy matching
    
    Args:
        field_evidence: List of evidence items from evidence agent
        ocr_pages: OCR data with word coordinates
        highlight_service: Instance of HighlightService for fuzzy matching
        
    Returns:
        field_coordinates: Dictionary mapping field names to coordinates
        {
            "Frequency": {
                "coordinates": [
                    {
                        "page": 3,
                        "bbox": {...},
                        "evidence_text": "...",
                        "confidence": "high"
                    }
                ]
            }
        }
    """
    logger.info("Converting evidence to highlight coordinates...")
    
    field_coordinates = {}
    
    # Build page lines for fuzzy matching
    page_lines_map = highlight_service.group_words_into_lines(ocr_pages)
    
    for evidence in field_evidence:
        field_name = evidence.get("field_name")
        evidence_text = evidence.get("evidence_text")
        page_number = evidence.get("page_number")
        confidence = evidence.get("confidence", "medium")
        
        if not field_name or not evidence_text:
            logger.warning(f"Skipping evidence with missing field_name or evidence_text: {evidence}")
            continue
        
        # Use specialized evidence matching with normalization and context
        matches = highlight_service.find_evidence_matches(
            evidence_text=evidence_text,
            ocr_results=ocr_pages,
            field_name=field_name,
            context_section=evidence.get("context_section") or evidence.get("section_context"),
            page_number=page_number if isinstance(page_number, int) else None,
            page_lines=page_lines_map
        )
        
        if matches:
            # Matches are already filtered by page and context in find_evidence_matches
            
            # Convert to coordinate format
            coords = []
            for match in matches:
                coords.append({
                    "page": match["page_number"],
                    "bbox": match["bbox"],
                    "line_bbox": match.get("line_bbox") or match["bbox"],
                    "image_dimensions": match.get("image_dimensions"),
                    "word": match.get("word"),
                    "evidence_text": evidence_text,
                    "matched_token": match.get("matched_token"),
                    "similarity": match.get("similarity"),
                    "confidence": confidence
                })
            
            field_coordinates.setdefault(field_name, {"coordinates": []})["coordinates"].extend(coords)
            logger.info(f"  Added {len(coords)} coordinate(s) to '{field_name}' (Total: {len(field_coordinates[field_name]['coordinates'])})")
        else:
            logger.warning(f"  No coordinates found for '{field_name}' evidence text: '{evidence_text[:100]}...'")
    
    logger.info(f"Evidence-to-coordinate conversion complete: {len(field_coordinates)} fields mapped")
    
    return field_coordinates


def get_structured_coordinates(
    field_evidence: List[Dict],
    ocr_pages: List[Dict],
    highlight_service,
    template_fields: List[str] = None
) -> Dict[str, Any]:
    """
    Generate structured document_sources_coordinates for storage in FinalResult.
    
    Args:
        field_evidence: List of evidence items from evidence agent
        ocr_pages: OCR data with word coordinates
        highlight_service: Instance of HighlightService for fuzzy matching
        template_fields: Optional list of all expected field names to ensure they exist in output
        
    Returns:
        document_sources_coordinates: Structured dictionary matching user request
    """
    logger.info("Generating structured document_sources_coordinates...")
    
    # Initialize with empty lists for all expected fields
    structured_coords = {}
    if template_fields:
        for field in template_fields:
            structured_coords[field] = []
    
    # Build page lines for fuzzy matching
    page_lines_map = highlight_service.group_words_into_lines(ocr_pages)
    
    for evidence in field_evidence:
        field_name = evidence.get("field_name")
        extracted_value = evidence.get("extracted_value")
        evidence_text = evidence.get("evidence_text")
        page_num_hint = evidence.get("page_number")
        
        if not field_name or not extracted_value or not evidence_text:
            continue
            
        # Use setdefault to ensure the field_name key exists
        structured_coords.setdefault(field_name, [])

        # Find if the value already has an entry
        existing_val_entry = next((item for item in structured_coords[field_name] if item["value"] == extracted_value), None)

        # Use highlighting service to find matches
        matches = highlight_service.find_evidence_matches(
            evidence_text=evidence_text,
            ocr_results=ocr_pages,
            field_name=field_name,
            context_section=evidence.get("context_section") or evidence.get("section_context"),
            page_number=page_num_hint if isinstance(page_num_hint, int) else None,
            page_lines=page_lines_map
        )
        
        # If no matches were found, we only add an entry if it doesn't exist yet.
        if not matches:
            if not existing_val_entry:
                structured_coords[field_name].append({
                    "value": extracted_value,
                    "evidence": []
                })
            continue
            
        # If matches were found, format them
        evidence_items = []
        for match in matches:
            bbox = match["bbox"]
            # Convert {x, y, w, h} to [x1, y1, x2, y2]
            bbox_list = [
                float(bbox["x"]),
                float(bbox["y"]),
                float(bbox["x"] + bbox["width"]),
                float(bbox["y"] + bbox["height"])
            ]
            
            evidence_items.append({
                "page": match["page_number"],
                "bbox": bbox_list
            })
            
        # Add the new evidence to the existing entry or create a new one
        if existing_val_entry:
            existing_val_entry["evidence"].extend(evidence_items)
        else:
            structured_coords[field_name].append({
                "value": extracted_value,
                "evidence": evidence_items
            })
            
    logger.info(f"Structured coordinates generated for {len(structured_coords)} fields")
    return structured_coords
