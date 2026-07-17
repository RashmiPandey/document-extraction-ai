"""
Common utility functions shared across the application
"""
from typing import Dict, Any


def is_item_active(item: Dict[str, Any]) -> bool:
    """
    Checks if an item is active by looking for 'isActive' or 'is_active' keys.
    
    This helper supports both camelCase (isActive) and snake_case (is_active)
    naming conventions for the active status field.
    
    Args:
        item: Dictionary that may contain 'isActive' or 'is_active' key
        
    Returns:
        bool: True if the item is active (or if no status field exists, defaults to True),
              False if explicitly marked as inactive
              
    Examples:
        >>> is_item_active({"isActive": True})
        True
        >>> is_item_active({"is_active": False})
        False
        >>> is_item_active({"name": "test"})  # No active field
        True
    """
    return item.get("isActive", item.get("is_active", True))
