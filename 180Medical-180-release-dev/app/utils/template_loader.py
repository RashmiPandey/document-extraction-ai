"""
Template loading utility for LangGraph workflow
"""
from typing import Any, Dict, Tuple
from app.db.sync_session import SessionLocal
from app.db.models import Template
from app.config.templates import FIELD_DESCRIPTIONS
from app.utils.common import is_item_active
from app.utils.template_processor import expand_comma_separated_parameters
import logging

logger = logging.getLogger(__name__)


def filter_active_template(template: Dict[str, Any]) -> Dict[str, Any]:
    """
    Return a copy of the template that contains ONLY active categories and,
    within each active category, ONLY active parameters.

    Rules:
    - A category is skipped entirely when its first item has
      ``isActive=False`` (or ``is_active=False``).
    - A parameter is skipped when it has ``isActive=False`` /
      ``is_active=False``.
    - Items that carry no active-flag field default to active (True).

    This function is the single place that enforces active-only filtering.
    Because ``original_template_structure`` is built from the return value
    of this function, **every** prompt version (v2.7, v2.8, v3, …) and
    every downstream consumer (validation_agent, output_restructure) will
    automatically respect the active/inactive flags without any per-version
    changes.
    """
    filtered: Dict[str, Any] = {}
    skipped_categories = []
    total_params_removed = 0

    for category_name, category_list in template.items():
        # Pass through non-list values unchanged (edge case / Format 3)
        if not isinstance(category_list, list) or not category_list:
            filtered[category_name] = category_list
            continue

        first_item = category_list[0]
        if not isinstance(first_item, dict):
            # If the first item is not a dict, pass the whole list through
            filtered[category_name] = category_list
            continue

        # Skip the whole category if its first item is marked inactive
        if is_item_active(first_item) is False:
            skipped_categories.append(category_name)
            continue

        # If the first item is active, process all items in the category_list
        active_category_items = []
        for item in category_list:
            if not isinstance(item, dict):
                # Non-dict items in the list (e.g., strings) are kept as-is
                active_category_items.append(item)
                continue
            
            # Keep the dict item but strip inactive parameters
            params = item.get("parameters", [])
            active_params = []
            if isinstance(params, list):
                for p in params:
                    if not isinstance(p, dict):
                        continue
                    if is_item_active(p) is False:
                        total_params_removed += 1
                    else:
                        active_params.append(p)
                filtered_item = {**item, "parameters": active_params}
            else:
                filtered_item = item
            
            active_category_items.append(filtered_item)

        # Only add the category to 'filtered' if there are active items
        if active_category_items:
            filtered[category_name] = active_category_items

    # Summary
    logger.info(f"[TEMPLATE_FILTER] --- FILTER SUMMARY ---")
    logger.info(f"[TEMPLATE_FILTER] Total categories in template : {len(template)}")
    logger.info(f"[TEMPLATE_FILTER] Active categories (-> LLM)   : {len(filtered)} -> {list(filtered.keys())}")
    logger.info(f"[TEMPLATE_FILTER] Skipped categories (inactive): {len(skipped_categories)} -> {skipped_categories}")
    logger.info(f"[TEMPLATE_FILTER] Parameters removed (inactive): {total_params_removed}")
    logger.info(f"[TEMPLATE_FILTER] --- END FILTER ---")
    return filtered


class TemplateNotFoundError(Exception):
    """Raised when template is not found or invalid"""
    pass


def load_template_config(template_id: int) -> Tuple[Dict[str, str], Dict[str, str], Dict]:
    """
    Load template configuration from database
    
    Args:
        template_id: ID of the template to load (required)
        
    Returns:
        Tuple of (template_config, field_descriptions, original_template)
        - template_config: Dict with field names as keys and empty strings as values (flattened)
        - field_descriptions: Dict with field names as keys and descriptions as values
        - original_template: Original template structure from database (for restructuring)
        
    Raises:
        TemplateNotFoundError: If template_id is None, not found, or inactive
    """
    # Strict validation - no fallback
    if template_id is None:
        raise TemplateNotFoundError("template_id is required. No template specified for this file.")
    
    db = SessionLocal()
    try:
        # Fetch template from database
        template = db.query(Template).filter(
            Template.template_id == template_id,
            Template.is_deleted == False,
            Template.is_active == True
        ).first()
        
        if not template:
            raise TemplateNotFoundError(
                f"Template with ID {template_id} not found or is inactive. "
                f"Please ensure the template exists and is active."
            )
        
        logger.info(f"Loaded template: {template.template_name} (ID: {template_id}, Version: {template.version}, Updated: {template.updated_at})")
        
        # STEP 1: Expand comma-separated parameters BEFORE flattening
        # This ensures backward compatibility:
        # - Single parameters: "Frequency" -> stays as "Frequency" 
        # - Comma-separated: "QID, TID, FID" -> expands to ["QID", "TID", "FID"]
        expanded_template = expand_comma_separated_parameters(template.template)

        # STEP 1b: Strip inactive categories and parameters BEFORE downstream
        # use.  This is the single, universal enforcement point — all prompt
        # versions (v2.7, v2.8, v3, …) inherit the correct filtered view
        # through original_template_structure without any per-version changes.
        expanded_template = filter_active_template(expanded_template)
        
        # STEP 2: Convert template from database format to LangGraph format
        # Support TWO formats:
        # Format 1 (Simple): {"Category": ["field1", "field2"]}
        # Format 2 (Complex): {"category": [{"parameters": [{"name": "field1"}]}]}
        
        template_config = {}
        field_descriptions = {}
        
        for category, value in expanded_template.items():
            # Check if this is Format 1 (list of strings) or Format 2 (list of dicts)
            if isinstance(value, list):
                if len(value) > 0:
                    # Check first element to determine format
                    if isinstance(value[0], str):
                        # Format 1: Simple list of field names
                        for field_name in value:
                            template_config[field_name] = ""
                            field_descriptions[field_name] = FIELD_DESCRIPTIONS.get(
                                field_name,
                                f"Extract {field_name} from the document"
                            )
                    elif isinstance(value[0], dict):
                        # Format 2: Complex nested structure
                        for item in value:
                            # Check if category is active (support both isActive and is_active)
                            # Only process if explicitly active
                            if is_item_active(item) is False:
                                logger.debug(f"Skipping inactive category: {item.get('category_medical_context', 'Unknown')}")
                                continue

                            # Extract parameters if they exist
                            if "parameters" in item and isinstance(item["parameters"], list):
                                for param in item["parameters"]:
                                    if isinstance(param, dict) and "name" in param:
                                        field_name = param["name"]
                                        # Check if parameter is active (support both isActive and is_active)
                                        # Only include if explicitly active
                                        if is_item_active(param) is False:
                                            logger.debug(f"Skipping inactive parameter: {field_name}")
                                            continue
                                        
                                        # Parameter is active, include it
                                        template_config[field_name] = ""
                                        field_descriptions[field_name] = FIELD_DESCRIPTIONS.get(
                                            field_name,
                                            f"Extract {field_name} from the document"
                                        )
            elif isinstance(value, dict):
                # Format 3: Direct field definitions {"field1": {"description": "..."}}
                template_config[category] = ""
                field_descriptions[category] = value.get("description", f"Extract {category} from the document")
        
        if not template_config:
            logger.warning(
                f"Template {template_id} has no valid fields. "
                f"Continuing with empty extraction schema for context-only processing."
            )
        
        logger.info(f"Template converted: {list(template_config.keys())}")
        # Return flattened config + descriptions + filtered template structure.
        # expanded_template has already been passed through filter_active_template
        # above, so original_template_structure in state is always active-only.
        return template_config, field_descriptions, expanded_template
        
    except TemplateNotFoundError:
        # Re-raise template not found errors
        raise
    except Exception as e:
        logger.error(f"Error loading template {template_id}: {e}")
        raise TemplateNotFoundError(f"Failed to load template {template_id}: {str(e)}")
    finally:
        db.close()
