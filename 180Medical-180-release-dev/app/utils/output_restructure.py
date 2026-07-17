"""
Output restructuring utility for dynamic template support
Transforms flat extraction to match original template structure
"""
from typing import Dict, List, Any
import logging
from app.utils.common import is_item_active

logger = logging.getLogger(__name__)


def restructure_to_template_format(
    flat_extraction: Dict[str, str],
    original_template: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Restructure flat extraction output to match original template format
    
    Supports two template types:
    1. Simple (Type 1): Single category with multiple fields → Flat output
    2. Checklist (Type 2): Multiple categories with parameters → Structured output
    
    Args:
        flat_extraction: Extracted data in flat format {"field": "value"}
        original_template: Original template structure from database
        
    Returns:
        Restructured output matching template format
        
    Examples:
        Type 1 Input Template (Single Category):
            {"Medical Necessity": [{"parameters": [
                {"name": "Diagnosis"},
                {"name": "Frequency"}
            ]}]}
        Flat Extraction:
            {"Diagnosis": "Urinary retention", "Frequency": "4x daily"}
        Output:
            {"Diagnosis": "Urinary retention", "Frequency": "4x daily"}  # Stays flat
            
        Type 2 Input Template (Multiple Categories):
            {
                "Diagnosis": [{"parameters": [
                    {"name": "Urinary retention"},
                    {"name": "Incontinence"}
                ]}],
                "Frequency": [{"parameters": [
                    {"name": "Once Daily"},
                    {"name": "Twice Daily"}
                ]}]
            }
        Flat Extraction:
            {"Urinary retention": "Yes", "Incontinence": "", "Once Daily": "", "Twice Daily": "Yes"}
        Output:
            {
                "Diagnosis": {"parameters": [
                    {"name": "Urinary retention", "value": "Yes"},
                    {"name": "Incontinence", "value": ""}
                ]},
                "Frequency": {"parameters": [
                    {"name": "Once Daily", "value": ""},
                    {"name": "Twice Daily", "value": "Yes"}
                ]}
            }
    """
    logger.info("Restructuring output to match template format...")
    
    # Analyze template structure
    template_type, category_map = analyze_template_structure(original_template)
    
    if template_type == "simple":
        # Type 1: Return flat extraction as-is
        logger.info("Template Type 1 (simple) detected - returning flat structure")
        return flat_extraction
    
    elif template_type == "checklist":
        # Type 2: Build structured output
        logger.info("Template Type 2 (checklist) detected - building structured output")
        return build_structured_output(flat_extraction, category_map)
    
    else:
        # Unknown/mixed type - return flat as fallback
        logger.warning(f"Unknown template type - returning flat structure")
        return flat_extraction


def analyze_template_structure(template: Dict[str, Any]) -> tuple:
    """
    Analyze template to determine type and build parameter map
    
    Detection Logic:
    - Type 1 (Simple): ONE category with multiple parameters → Flat output
      Example: {"Medical Necessity": [{"parameters": [{"name": "Diagnosis"}, ...]}]}
      
    - Type 2 (Checklist): MULTIPLE categories each with parameters → Structured output 
      Example: {"Diagnosis": [...], "Frequency": [...], "Permanency": [...]}
    
    Returns:
        (template_type, category_map)
        - template_type: "simple" or "checklist"
        - category_map: {category: [parameter_names]}
    """
    category_map = {}
    
    for category, value in template.items():
        if not isinstance(value, list) or len(value) == 0:
            continue
            
        # Get parameters from first item in list
        item = value[0]
        if not isinstance(item, dict) or "parameters" not in item:
            continue
        
        # Check if category is active (support both isActive and is_active)
        if is_item_active(item) is False:
            logger.debug(f"Skipping inactive category in restructure: {category}")
            continue
            
        parameters = item.get("parameters", [])
        if not isinstance(parameters, list):
            continue
            
        # Extract parameter names
        param_names = []
        for param in parameters:
            if isinstance(param, dict) and "name" in param:
                # Check if parameter is active (support both isActive and is_active)
                if is_item_active(param) is False:
                    logger.debug(f"Skipping inactive parameter in restructure: {param['name']}")
                    continue
                # Only include active parameters
                param_names.append(param["name"].strip())
        
        category_map[category] = param_names
    
    # KEY DETECTION LOGIC:
    # Type 1 (simple): Template has ONLY 1 category → Flat output
    # Type 2 (checklist): Template has MULTIPLE categories → Structured output
    num_categories = len(category_map)
    
    if num_categories <= 1:
        # Single category with multiple fields → Flat output
        template_type = "simple"
    else:
        # Multiple categories → Structured output
        template_type = "checklist"
    
    logger.info(f"Template analysis: type={template_type}, categories={num_categories}, total_params={sum(len(p) for p in category_map.values())}")
    
    return template_type, category_map


def build_structured_output(
    flat_extraction: Dict[str, str],
    category_map: Dict[str, List[str]]
) -> Dict[str, Any]:
    """
    Build structured output for Type 2 (checklist) templates
    
    Args:
        flat_extraction: {"param1": "value1", "param2": "value2"}
        category_map: {"Category1": ["param1", "param2"]}
        
    Returns:
        {
            "Category1": {
                "parameters": [
                    {"name": "param1", "value": "value1"},
                    {"name": "param2", "value": "value2"}
                ]
            }
        }
    """
    structured_output = {}
    
    for category, param_names in category_map.items():
        # Build parameters list for this category
        parameters = []
        
        for param_name in param_names:
            # Get value from flat extraction (default to empty string)
            value = flat_extraction.get(param_name, "")
            
            parameters.append({
                "name": param_name,
                "value": value
            })
        
        # Add to structured output (without category_medical_context)
        structured_output[category] = {
            "parameters": parameters
        }
    
    logger.info(f"Built structured output with {len(structured_output)} categories")
    return structured_output


def restructure_to_document_output(
    flat_extraction: Dict[str, Any],
    file_id: int,
    document_id: str,
    transaction_id: str,
    template_id: int
) -> Dict[str, Any]:
    """
    Restructure flat extraction to document_output format (v2.2)
    
    This format is used for intelligent agent consumption and includes:
    - Metadata: transaction_id, document_id, file_id, template_id
    - document_output: Category-level values (string or array based on LLM output)
    
    Args:
        flat_extraction: Extracted data in category-level format from v2.2 prompt
                        {"Diagnosis": ["value1", "value2"], "Frequency": "value"}
        file_id: File ID from file_info table
        document_id: Document ID from file_info or empty string
        transaction_id: Transaction ID from transaction_block or empty string
        template_id: Template ID from template table
        
    Returns:
        Document output format:
        {
            "transaction_id": "TXN_123" or "",
            "document_id": "DOC_456" or "",
            "file_id": 789,
            "template_id": 118,
            "document_output": {
                "Diagnosis": ["value1", "value2"],
                "Frequency": "single value"
            }
        }
    """
    logger.info(f"Restructuring to document_output format for file_id={file_id}, template_id={template_id}")
    
    # Build the document output structure
    document_output = {
        "transaction_id": transaction_id if transaction_id else "",
        "document_id": document_id if document_id else "",
        "file_id": file_id,
        "template_id": template_id,
        "document_output": flat_extraction  # Direct pass-through of category-level values
    }
    
    logger.info(f"Document output created with {len(flat_extraction)} categories")
    
    return document_output
