"""
Template processor utility for comma-separated parameter expansion

This module handles the expansion of comma-separated parameter names into individual parameters.
For example: "QID, TID, FID" becomes three separate parameters: ["QID", "TID", "FID"]

This ensures backward compatibility - single parameters work as before, comma-separated ones get expanded.
"""
from typing import Dict, Any, List
import logging

logger = logging.getLogger(__name__)


def expand_comma_separated_parameters(template: Dict[str, Any]) -> Dict[str, Any]:
    """
    Expand comma-separated parameter names into individual parameters
    
    This function processes a template and expands any parameter names that contain commas
    into separate individual parameters. This allows users to input: "QID, TID, FID"
    and have it automatically expanded into three separate parameters.
    
    Args:
        template: Original template structure from database
        
    Returns:
        Modified template with expanded parameters
        
    Algorithm:
        1. Iterate through all categories
        2. For each parameter in a category:
           - Check if the parameter name contains a comma
           - If yes: Split by comma and create separate parameters for each
           - If no: Keep the parameter as-is (backward compatibility)
        3. Replace the parameters list with the expanded version
        
    Examples:
        Input:
            {
                "Frequency": [{
                    "isActive": true,
                    "parameters": [
                        {"name": "QID, TID, FID", "isActive": true}
                    ]
                }]
            }
        
        Output:
            {
                "Frequency": [{
                    "isActive": true,
                    "parameters": [
                        {"name": "QID", "isActive": true},
                        {"name": "TID", "isActive": true},
                        {"name": "FID", "isActive": true}
                    ]
                }]
            }
            
        Single Parameter (backward compatible):
            Input:  {"name": "Catheterization Frequency", "isActive": true}
            Output: {"name": "Catheterization Frequency", "isActive": true}  # Unchanged
    """
    logger.info("Processing template for comma-separated parameter expansion...")
    
    # Track expansion statistics
    total_parameters_before = 0
    total_parameters_after = 0
    expanded_count = 0
    
    # Create a deep copy to avoid modifying the original
    expanded_template = {}
    
    for category, value in template.items():
        if not isinstance(value, list) or len(value) == 0:
            # Not a list or empty - keep as-is
            expanded_template[category] = value
            continue
        
        # Process each item in the category list
        expanded_category_items = []
        
        for item in value:
            if not isinstance(item, dict):
                # Not a dict - keep as-is
                expanded_category_items.append(item)
                continue
            
            # Check if this item has parameters
            if "parameters" not in item or not isinstance(item["parameters"], list):
                # No parameters or not a list - keep as-is
                expanded_category_items.append(item)
                continue
            
            # Expand parameters
            original_parameters = item["parameters"]
            expanded_parameters = []
            
            for param in original_parameters:
                if not isinstance(param, dict) or "name" not in param:
                    # Not a valid parameter - keep as-is
                    expanded_parameters.append(param)
                    total_parameters_before += 1
                    total_parameters_after += 1
                    continue
                
                param_name = param["name"]
                total_parameters_before += 1
                
                # Use helper function to split parameter name
                individual_names = split_parameter_name(param_name)
                total_parameters_after += len(individual_names)
                
                if len(individual_names) > 1:
                    # Parameter name was expanded
                    logger.info(f"Expanding '{param_name}' into {len(individual_names)} parameters: {individual_names}")
                    expanded_count += 1
                    
                    for individual_name in individual_names:
                        # Create a new parameter with the same properties
                        expanded_param = param.copy()
                        expanded_param["name"] = individual_name
                        expanded_parameters.append(expanded_param)
                else:
                    # No comma - keep as-is (backward compatibility)
                    expanded_parameters.append(param)
            
            # Update the item with expanded parameters
            expanded_item = item.copy()
            expanded_item["parameters"] = expanded_parameters
            expanded_category_items.append(expanded_item)
        
        # Update category with expanded items
        expanded_template[category] = expanded_category_items
    
    # Log expansion summary
    logger.info(f"Template expansion complete:")
    logger.info(f"  - Parameters before: {total_parameters_before}")
    logger.info(f"  - Parameters after: {total_parameters_after}")
    logger.info(f"  - Expanded parameters: {expanded_count}")
    logger.info(f"  - New parameters created: {total_parameters_after - total_parameters_before}")
    
    return expanded_template


def is_comma_separated_parameter(param_name: str) -> bool:
    """
    Check if a parameter name contains comma-separated values
    
    Args:
        param_name: Parameter name to check
        
    Returns:
        True if parameter contains commas, False otherwise
    """
    return "," in param_name


def split_parameter_name(param_name: str) -> List[str]:
    """
    Split a comma-separated parameter name into individual names
    
    Args:
        param_name: Parameter name (may contain commas)
        
    Returns:
        List of individual parameter names (trimmed)
        
    Examples:
        "QID, TID, FID" -> ["QID", "TID", "FID"]
        "Single Parameter" -> ["Single Parameter"]
    """
    if is_comma_separated_parameter(param_name):
        return [name.strip() for name in param_name.split(",") if name.strip()]
    else:
        return [param_name]
