"""Template management routes"""
import logging
import uuid
import json
import re
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, func, and_, desc, asc
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
from deepdiff import DeepDiff

from app.api.deps import get_session, get_current_user, require_superuser, get_current_db_user
from app.db.models import Template, TemplateType, User, TemplateAudit, UserRole
from app.schemas import TemplateCreate, TemplateUpdate, TemplateRead, TemplateListResponse, TemplateSearchRequest, TemplateAuditListResponse, TemplatePublicRead, TemplatePublicListResponse, TemplateTypeRead
from typing import Literal
from app.utils.ocr_only import TEMPLATE_TYPE_DEFAULT, normalize_template_type

logger = logging.getLogger(__name__)

DEFAULT_TEMPLATE_TYPE_CODE = TEMPLATE_TYPE_DEFAULT


def _build_template_with_users_query(template_filter=None) -> select:
    """
    Build a query to fetch templates with creator and updater user names.

    Args:
        template_filter: Optional SQLAlchemy filter condition for templates

    Returns:
        SQLAlchemy select statement
    """
    # Create aliases for User table to handle creator and updater separately
    CreatorUser = aliased(User, name='creator')
    UpdaterUser = aliased(User, name='updater')
    TypeLookup = aliased(TemplateType, name='template_type_lookup')

    # Build base query with template and user name joins
    query = select(
        Template,
        func.concat(CreatorUser.first_name, ' ', CreatorUser.last_name).label('created_by_name'),
        func.concat(UpdaterUser.first_name, ' ', UpdaterUser.last_name).label('updated_by_name'),
        TypeLookup,
    ).outerjoin(
        CreatorUser, Template.created_by == CreatorUser.id
    ).outerjoin(
        UpdaterUser, Template.updated_by == UpdaterUser.id
    ).outerjoin(
        TypeLookup, Template.template_type_id == TypeLookup.id
    )

    # Apply filter if provided
    if template_filter is not None:
        query = query.where(template_filter)

    return query


def _create_template_read_from_row(row) -> TemplateRead:
    """
    Create a TemplateRead object from a database result row.

    Args:
        row: Database result row containing (template, created_by_name, updated_by_name)

    Returns:
        TemplateRead object with populated user names
    """
    template, created_by_name, updated_by_name, template_type = row
    template_read = TemplateRead.from_orm(template)
    template_read.created_by_name = created_by_name
    template_read.updated_by_name = updated_by_name
    _apply_template_type_to_response(template_read, template_type)
    return template_read


def _apply_template_type_to_response(response_obj, template_type: Optional[TemplateType]) -> None:
    if template_type:
        response_obj.template_type = TemplateTypeRead.from_orm(template_type)
        response_obj.template_type_code = normalize_template_type(template_type.code)
        response_obj.template_type_id = template_type.id
    else:
        response_obj.template_type = None
        response_obj.template_type_code = DEFAULT_TEMPLATE_TYPE_CODE


async def _get_default_template_type(session: AsyncSession) -> TemplateType:
    template_type = await session.scalar(
        select(TemplateType).where(TemplateType.code == DEFAULT_TEMPLATE_TYPE_CODE)
    )
    if not template_type:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Default template type is not configured. Run scripts/add_template_type.sql.",
        )
    return template_type


async def _get_template_type_for_write(
    session: AsyncSession,
    template_type_id: Optional[int],
) -> TemplateType:
    if template_type_id is None:
        return await _get_default_template_type(session)

    template_type = await session.scalar(
        select(TemplateType).where(
            and_(
                TemplateType.id == template_type_id,
                TemplateType.is_active == True,
            )
        )
    )
    if not template_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or inactive template_type_id",
        )
    return template_type


async def _get_template_type_for_template(session: AsyncSession, template: Template) -> TemplateType:
    template_type = await session.scalar(
        select(TemplateType).where(TemplateType.id == template.template_type_id)
    )
    return template_type or await _get_default_template_type(session)


def _template_response_from_model(
    template: Template,
    template_type: Optional[TemplateType],
) -> TemplateRead:
    template_read = TemplateRead.from_orm(template)
    _apply_template_type_to_response(template_read, template_type)
    return template_read


def generate_trace_id() -> str:
    """Generate a unique trace ID for request tracking"""
    return f"trace-{uuid.uuid4().hex[:16]}"


def _map_template_to_aida_format(template: Template, template_type_code: Optional[str] = None) -> Dict[str, Any]:
    """
    Map internal template model to AIDA API format.
    
    Args:
        template: Template database model instance
    
    Returns:
        Dictionary in AIDA template sync format
    """
    return {
        "id": template.template_id,
        "templateCode": str(template.template_id),
        "name": template.template_name,
        "description": template.template_description or "",
        "templateType": normalize_template_type(template_type_code),
        "isActive": template.is_active
    }


def _get_field_label(field_name: str) -> str:
    """
    Convert field name to human-readable label.
    
    Args:
        field_name: Technical field name (e.g., 'isActive', 'template_name')
    
    Returns:
        Human-readable label (e.g., 'Active Status', 'Template Name')
    """
    field_labels = {
        'template_name': 'Template Name',
        'template_description': 'Template Description',
        'primary_medical_context': 'Primary Medical Context',
        'template_type_id': 'Template Type',
        'template_type_code': 'Template Type',
        'is_active': 'Template Active Status',
        'isActive': 'Active Status',
        'name': 'Name',
        'parameters': 'Parameters',
        'category_medical_context': 'Category Medical Context'
    }
    return field_labels.get(field_name, field_name.replace('_', ' ').title())


def _format_value_for_display(field_name: str, value: Any) -> str:
    """
    Format a value for human-readable display.
    
    Args:
        field_name: The field name to determine formatting
        value: The value to format
    
    Returns:
        Formatted string for display
    """
    # Handle boolean values for isActive fields
    if field_name == 'isActive' or field_name == 'is_active':
        if isinstance(value, bool):
            return 'Active' if value else 'Inactive'
    
    # Handle None values
    if value is None:
        return 'Not Set'
    
    # Return string representation for other values
    return str(value)


def _get_parameter_name(values: dict, category: str, instance_index: int, parameter_index: int) -> Optional[str]:
    """
    Extract the parameter name from template values.
    
    Args:
        values: The template values dictionary (old_values or new_values)
        category: Category name
        instance_index: Index of the category instance
        parameter_index: Index of the parameter
    
    Returns:
        Parameter name if found, None otherwise
    """
    try:
        template = values.get('template', {})
        category_items = template.get(category, [])
        
        if instance_index < len(category_items):
            parameters = category_items[instance_index].get('parameters', [])
            if parameter_index < len(parameters):
                return parameters[parameter_index].get('name')
    except (KeyError, IndexError, TypeError, AttributeError):
        pass
    
    return None


def _build_json_path(parsed: Dict[str, Any]) -> str:
    """
    Build a human-readable JSON path from parsed components.
    
    Args:
        parsed: Parsed path components from _parse_deepdiff_path
    
    Returns:
        Human-readable JSON path string
    """
    parts = []
    
    # Add category if present
    if parsed.get('category'):
        parts.append(f"template.{parsed['category']}")
        
        # Add instance index
        if parsed.get('instance_index') is not None:
            parts.append(f"[{parsed['instance_index']}]")
        
        # Add parameters if present
        if parsed.get('parameter_index') is not None:
            parts.append(f".parameters[{parsed['parameter_index']}]")
        
        # Add field
        if parsed.get('field'):
            parts.append(f".{parsed['field']}")
    else:
        # Top-level field
        if parsed.get('field'):
            parts.append(parsed['field'])
    
    return ''.join(parts)


def _generate_change_description(change: Dict[str, Any], parameter_name: Optional[str] = None) -> str:
    """
    Generate a human-readable description of a change.
    
    Args:
        change: Change dictionary with field, old_value, new_value, etc.
        parameter_name: Optional parameter name for context
    
    Returns:
        Human-readable description string
    """
    field_label = change.get('field_label', change.get('field', 'Field'))
    old_display = change.get('old_value_display', str(change.get('old_value', '')))
    new_display = change.get('new_value_display', str(change.get('new_value', '')))
    category = change.get('category')
    change_type = change.get('change_type', 'value_changed')
    
    # Build description based on change type and context
    if change_type == 'value_changed':
        if category and parameter_name:
            return f"Parameter '{parameter_name}' in category '{category}' - {field_label} changed from '{old_display}' to '{new_display}'"
        elif category:
            return f"In category '{category}' - {field_label} changed from '{old_display}' to '{new_display}'"
        else:
            return f"{field_label} changed from '{old_display}' to '{new_display}'"
    
    elif change_type == 'field_added':
        if category and parameter_name:
            return f"Parameter '{parameter_name}' in category '{category}' - {field_label} added with value '{new_display}'"
        elif category:
            return f"In category '{category}' - {field_label} added with value '{new_display}'"
        else:
            return f"{field_label} added with value '{new_display}'"
    
    elif change_type == 'field_removed':
        if category and parameter_name:
            return f"Parameter '{parameter_name}' in category '{category}' - {field_label} removed (was '{old_display}')"
        elif category:
            return f"In category '{category}' - {field_label} removed (was '{old_display}')"
        else:
            return f"{field_label} removed (was '{old_display}')"
    
    else:
        return f"{field_label} {change_type}"



def _parse_deepdiff_path(path: str) -> Dict[str, Any]:
    """
    Parse deepdiff path string to extract structured information.
    Examples:
    - "root['template_name']" -> field: template_name
    - "root['template']['Personal Information'][0]['isActive']" -> category: Personal Information, instance_index: 0, field: isActive
    - "root['template']['Personal Information'][0]['parameters'][0]['name']" -> category: Personal Information, instance_index: 0, parameter_index: 0, field: name
    - "root['template']['Personal Information'][0]['parameters'][0]['isActive']" -> category: Personal Information, instance_index: 0, parameter_index: 0, field: isActive
    Returns dict with: field, category, instance_index, parameter_index, parameter_name
    """
    
    result = {
        'field': None,
        'category': None,
        'instance_index': None,
        'parameter_index': None,
        'parameter_name': None
    }
    
    # Remove 'root' prefix and strip
    path_clean = path.replace("root", "").strip()
    if not path_clean:
        return result
    
    # Extract all keys and indices using regex
    # Pattern matches: ['key'] or [0] or ['key with spaces'] or ["key"]
    # Improved regex to handle keys containing brackets or special characters
    pattern = r"\[(['\"]?)(.*?)\1\]"
    matches = re.findall(pattern, path_clean)
    
    if not matches:
        return result
    
    # Extract the parts (remove quotes from keys)
    parts = [match[1] for match in matches]
    
    if not parts:
        return result
    
    # Handle top-level fields (template_name, template_description, etc.)
    if parts[0] in ['template_name', 'template_description', 'primary_medical_context', 'template_type_id', 'template_type_code', 'is_active']:
        result['field'] = parts[0]
        return result
    
    # Handle template structure
    if parts[0] == 'template' and len(parts) > 1:
        result['category'] = parts[1]  # Category name (e.g., "Personal Information")
        
        # Parse the rest of the path step by step
        i = 2  # Start from index 2 (after 'template' and category name)
        
        # Look for category instance index (first numeric index after category name)
        if i < len(parts) and parts[i].isdigit():
            result['instance_index'] = int(parts[i])
            i += 1
        
        # Check what comes next
        if i < len(parts):
            if parts[i] == 'isActive':
                # Category-level isActive: ['template']['Category'][0]['isActive']
                result['field'] = 'isActive'
            elif parts[i] == 'category_medical_context':
                # Category-level medical context: ['template']['Category'][0]['category_medical_context']
                result['field'] = 'category_medical_context'
            elif parts[i] == 'parameters':
                # We're in parameters array: ['template']['Category'][0]['parameters']
                i += 1
                
                # Get parameter index (should be next)
                if i < len(parts) and parts[i].isdigit():
                    result['parameter_index'] = int(parts[i])
                    i += 1
                
                # Get parameter field (name, isActive, or other)
                if i < len(parts):
                    result['field'] = parts[i]
            else:
                # Some other field at category level
                result['field'] = parts[i]
    else:
        # Fallback: use last part as field name
        result['field'] = parts[-1] if parts else None
    
    return result


def _compute_detailed_changes(old_values: dict, new_values: dict) -> list:
    """
    Compute detailed changes between old and new template values using deepdiff.
    Returns a list of change dictionaries with human-readable information formatted for frontend display.
    
    Only returns the exact changes, not the entire JSON structure.
    """
    changes = []

    if not old_values or not new_values:
        return changes

    try:
        # Use deepdiff to find all changes
        diff = DeepDiff(
            old_values,
            new_values,
            ignore_order=False,
            verbose_level=2,
            exclude_paths=[]
        )

        # Process values_changed (modified values) - most common case here
        if 'values_changed' in diff:
            for path, change_info in diff['values_changed'].items():
                parsed = _parse_deepdiff_path(path)
                
                # Get field name from parsed result or fallback to extracting from path
                field_name = parsed.get('field')
                if not field_name:
                    # Fallback: try to extract from path - get the last part
                    # Improved regex to handle keys containing brackets
                    path_parts = re.findall(r"\[(['\"]?)(.*?)\1\]", path)
                    if path_parts:
                        field_name = path_parts[-1][1]
                    else:
                        # Last resort: use the raw path string if regex fails
                        field_name = path
                
                # Skip version field changes - not needed in audit log
                if field_name == 'version':
                    continue
                
                old_value = change_info.get('old_value')
                new_value = change_info.get('new_value')
                
                change = {
                    'change_type': 'value_changed',
                    'field': field_name,
                    'old_value': old_value,
                    'new_value': new_value
                }
                
                # Add category info if available
                if parsed.get('category'):
                    change['category'] = parsed['category']
                if parsed.get('instance_index') is not None:
                    change['instance_index'] = parsed['instance_index']
                if parsed.get('parameter_name'):
                    change['parameter'] = parsed['parameter_name']
                if parsed.get('parameter_index') is not None:
                    change['parameter_index'] = parsed['parameter_index']
                
                # Enrich with frontend-friendly fields
                change['field_label'] = _get_field_label(field_name)
                change['old_value_display'] = _format_value_for_display(field_name, old_value)
                change['new_value_display'] = _format_value_for_display(field_name, new_value)
                change['path'] = _build_json_path(parsed)
                
                # Get parameter name if this is a parameter-level change
                parameter_name = None
                if parsed.get('category') and parsed.get('parameter_index') is not None:
                    # Try to get parameter name from new_values first, fallback to old_values
                    parameter_name = _get_parameter_name(
                        new_values, 
                        parsed['category'], 
                        parsed.get('instance_index', 0), 
                        parsed['parameter_index']
                    )
                    if not parameter_name:
                        parameter_name = _get_parameter_name(
                            old_values, 
                            parsed['category'], 
                            parsed.get('instance_index', 0), 
                            parsed['parameter_index']
                        )
                    if parameter_name:
                        change['parameter_name'] = parameter_name
                
                # Generate human-readable description
                change['description'] = _generate_change_description(change, parameter_name)
                
                changes.append(change)

        # Process dictionary_item_added (new keys/items)
        if 'dictionary_item_added' in diff:
            for path in diff['dictionary_item_added']:
                parsed = _parse_deepdiff_path(path)
                new_value = _get_nested_value(new_values, path)

                field_name = parsed.get('field')
                if not field_name:
                    # Extract field name from path - get the last part
                    path_parts = re.findall(r"\[(['\"]?)(.*?)\1\]", path)
                    if path_parts:
                        field_name = path_parts[-1][1]
                    else:
                        field_name = path

                # Skip version field changes
                if field_name == 'version':
                    continue

                change = {
                    'change_type': 'field_added',
                    'field': field_name,
                    'new_value': new_value
                }

                if parsed.get('category'):
                    change['category'] = parsed['category']
                if parsed.get('instance_index') is not None:
                    change['instance_index'] = parsed['instance_index']
                if parsed.get('parameter_name'):
                    change['parameter'] = parsed['parameter_name']
                if parsed.get('parameter_index') is not None:
                    change['parameter_index'] = parsed['parameter_index']
                
                # Enrich with frontend-friendly fields
                change['field_label'] = _get_field_label(field_name)
                change['new_value_display'] = _format_value_for_display(field_name, new_value)
                change['path'] = _build_json_path(parsed)
                
                # Get parameter name if applicable
                parameter_name = None
                if parsed.get('category') and parsed.get('parameter_index') is not None:
                    parameter_name = _get_parameter_name(
                        new_values, 
                        parsed['category'], 
                        parsed.get('instance_index', 0), 
                        parsed['parameter_index']
                    )
                    if parameter_name:
                        change['parameter_name'] = parameter_name
                
                change['description'] = _generate_change_description(change, parameter_name)

                changes.append(change)

        # Process dictionary_item_removed (deleted keys/items)
        if 'dictionary_item_removed' in diff:
            for path in diff['dictionary_item_removed']:
                parsed = _parse_deepdiff_path(path)
                old_value = _get_nested_value(old_values, path)

                field_name = parsed.get('field')
                if not field_name:
                    # Extract field name from path - get the last part
                    path_parts = re.findall(r"\[(['\"]?)(.*?)\1\]", path)
                    if path_parts:
                        field_name = path_parts[-1][1]
                    else:
                        field_name = path

                # Skip version field changes
                if field_name == 'version':
                    continue

                change = {
                    'change_type': 'field_removed',
                    'field': field_name,
                    'old_value': old_value
                }

                if parsed.get('category'):
                    change['category'] = parsed['category']
                if parsed.get('instance_index') is not None:
                    change['instance_index'] = parsed['instance_index']
                if parsed.get('parameter_name'):
                    change['parameter'] = parsed['parameter_name']
                if parsed.get('parameter_index') is not None:
                    change['parameter_index'] = parsed['parameter_index']
                
                # Enrich with frontend-friendly fields
                change['field_label'] = _get_field_label(field_name)
                change['old_value_display'] = _format_value_for_display(field_name, old_value)
                change['path'] = _build_json_path(parsed)
                
                # Get parameter name if applicable
                parameter_name = None
                if parsed.get('category') and parsed.get('parameter_index') is not None:
                    parameter_name = _get_parameter_name(
                        old_values, 
                        parsed['category'], 
                        parsed.get('instance_index', 0), 
                        parsed['parameter_index']
                    )
                    if parameter_name:
                        change['parameter_name'] = parameter_name
                
                change['description'] = _generate_change_description(change, parameter_name)

                changes.append(change)

        # Process iterable_item_added (items added to lists)
        if 'iterable_item_added' in diff:
            for path, added_items in diff['iterable_item_added'].items():
                parsed = _parse_deepdiff_path(path)
                
                change = {
                    'change_type': 'item_added',
                    'field': parsed['field'] or 'item',
                    'new_value': added_items
                }
                
                if parsed['category']:
                    change['category'] = parsed['category']
                if parsed['instance_index'] is not None:
                    change['instance_index'] = parsed['instance_index']
                
                changes.append(change)

        # Process iterable_item_removed (items removed from lists)
        if 'iterable_item_removed' in diff:
            for path, removed_items in diff['iterable_item_removed'].items():
                parsed = _parse_deepdiff_path(path)
                
                change = {
                    'change_type': 'item_removed',
                    'field': parsed['field'] or 'item',
                    'old_value': removed_items
                }
                
                if parsed['category']:
                    change['category'] = parsed['category']
                if parsed['instance_index'] is not None:
                    change['instance_index'] = parsed['instance_index']
                
                changes.append(change)

    except Exception as e:
        logger.error(f"Error computing changes with deepdiff: {e}")
        return []

    # Post-processing: Merge category renames
    # Optimized O(n) implementation using dictionaries
    final_changes = []
    added_changes_by_value = {}
    removed_changes_by_value = {}
    other_changes = []

    for change in changes:
        try:
            if change['change_type'] == 'field_added':
                value = change.get('new_value')
                # Use json dumps for reliable comparison of complex objects
                key = json.dumps(value, sort_keys=True)
                added_changes_by_value[key] = change
            elif change['change_type'] == 'field_removed':
                value = change.get('old_value')
                key = json.dumps(value, sort_keys=True)
                removed_changes_by_value[key] = change
            else:
                other_changes.append(change)
        except (TypeError, ValueError):
            # Value is not JSON serializable, treat as a regular change
            other_changes.append(change)

    # Match removed and added items with same value
    for value_key, removed_change in removed_changes_by_value.items():
        if value_key in added_changes_by_value:
            added_change = added_changes_by_value.pop(value_key)
            old_name = removed_change['field']
            new_name = added_change['field']

            merged_change = {
                'change_type': 'value_changed',
                'field': old_name,
                'field_label': old_name, # Use old name as label
                'old_value': old_name,
                'new_value': new_name,
                'old_value_display': old_name,
                'new_value_display': new_name,
                'path': removed_change.get('path', ''),
                'description': f"Category renamed from '{old_name}' to '{new_name}'"
            }
            final_changes.append(merged_change)
        else:
            final_changes.append(removed_change)

    # Add remaining added changes and other changes
    final_changes.extend(added_changes_by_value.values())
    final_changes.extend(other_changes)

    # Second pass: Detect Category Rename + Modification
    return _detect_and_merge_modified_renames(final_changes)


def _detect_and_merge_modified_renames(changes: list) -> list:
    """
    Second pass: Detect Category Rename + Modification.
    If we have exactly one unmatched category addition and one removal,
    assume it's a rename where the content also changed.
    """
    unmatched_cat_adds = []
    unmatched_cat_removes = []
    indices_to_remove = set()
    
    for i, change in enumerate(changes):
        # Check if it's a category change (and not a parameter/field inside a category)
        if (change.get('category') and 
            change.get('instance_index') is None and 
            change.get('parameter_index') is None):
            
            if change['change_type'] == 'field_added':
                unmatched_cat_adds.append((i, change))
            elif change['change_type'] == 'field_removed':
                unmatched_cat_removes.append((i, change))
    
    # If exactly one of each, assume rename with modification
    if len(unmatched_cat_adds) == 1 and len(unmatched_cat_removes) == 1:
        add_idx, add_change = unmatched_cat_adds[0]
        rem_idx, rem_change = unmatched_cat_removes[0]
        
        # Mark for removal
        indices_to_remove.add(add_idx)
        indices_to_remove.add(rem_idx)
        
        old_name = rem_change['field']
        new_name = add_change['field']
        
        # 1. Create Rename Event
        rename_event = {
            'change_type': 'value_changed',
            'field': old_name,
            'field_label': old_name,
            'old_value': old_name,
            'new_value': new_name,
            'old_value_display': old_name,
            'new_value_display': new_name,
            'path': rem_change.get('path', ''),
            'description': f"Category renamed from '{old_name}' to '{new_name}'"
        }
        
        # 2. Compute Internal Changes
        # Wrap values to simulate them being under the NEW category name
        # This ensures paths in the diff are correct (e.g. template.NewName[0]...)
        wrapper_old = {'template': {new_name: rem_change['old_value']}}
        wrapper_new = {'template': {new_name: add_change['new_value']}}
        
        # Recursive call to get internal differences
        # We catch exceptions to be safe
        internal_changes = []
        try:
            internal_changes = _compute_detailed_changes(wrapper_old, wrapper_new)
        except Exception as e:
            logger.warning(f"Failed to compute internal changes for renamed category: {e}")
        
        # Construct new final list
        new_final_changes = []
        for i, change in enumerate(changes):
            if i not in indices_to_remove:
                new_final_changes.append(change)
        
        new_final_changes.append(rename_event)
        new_final_changes.extend(internal_changes)
        
        return new_final_changes

    return changes


def _get_nested_value(data: dict, path: str) -> Any:
    """
    Helper function to get nested value from dictionary using deepdiff path strings.
    """
    try:
        # Remove 'root' prefix
        path_clean = path.replace("root", "").strip()
        # Extract keys and indices
        pattern = r"\[(['\"]?)(.*?)\1\]"
        matches = re.findall(pattern, path_clean)
        parts = [match[1] for match in matches]
        
        value = data
        for part in parts:
            if isinstance(value, dict):
                value = value.get(part)
            elif isinstance(value, list) and part.isdigit():
                value = value[int(part)]
            else:
                return None
            if value is None:
                return None
        return value
    except (KeyError, IndexError, ValueError, TypeError):
        return None


async def create_template_audit_log(
    user_id: int,
    action: str,
    template_id: int,
    session: AsyncSession,
    old_values: dict = None,
    new_values: dict = None,
    template_status: bool = None,
    trace_id: str = None
):
    """
    Async function to create template audit logs in background.
    Creates its own database session to avoid transaction conflicts.
    """
    try:
        # Get user name from user_id using the provided session
        user_query = select(func.concat(User.first_name, ' ', User.last_name)).where(User.id == user_id)
        user_name = await session.scalar(user_query)

        # Generate trace_id if not provided
        if not trace_id:
            trace_id = generate_trace_id()

        # Compute changes based on action
        changes = None
        if action == 'CREATE' and new_values is not None:
            # For CREATE, generate changes showing what was created
            try:
                # Create a minimal old_values to compare against
                empty_old = {}
                changes = _compute_detailed_changes(empty_old, new_values)
            except Exception as diff_error:
                logger.warning(f"Failed to compute changes for template creation {template_id}: {diff_error}")
                changes = None
        elif action == 'UPDATE' and old_values is not None and new_values is not None:
            # Compute detailed changes for UPDATE operations
            try:
                changes = _compute_detailed_changes(old_values, new_values)
            except Exception as diff_error:
                logger.warning(f"Failed to compute detailed changes for template {template_id}: {diff_error}")
                changes = None  # Fallback to None if diff computation fails
        elif action == 'DELETE':
            # For DELETE, changes is None (no diff needed)
            changes = None

        audit_log = TemplateAudit(
            user_id=user_id,
            user_name=user_name,
            template_id=template_id,
            action=action,
            old_json=old_values,  # Store the previous template JSON
            changes=changes,  # Store the detailed changes
            template_status=template_status,  # Store the template status at audit time
            trace_id=trace_id  # Store the trace ID
        )
        session.add(audit_log)
        # Note: No commit here - let the caller handle transaction management
        logger.info(f"Template audit log created: {action} for template {template_id} (trace: {trace_id})")

    except Exception as e:
        logger.error(f"Failed to create template audit log: {e}")
        raise  # Re-raise to let caller handle the error

router = APIRouter(prefix="/templates", tags=["Templates"])


@router.get("/types/list", response_model=List[TemplateTypeRead])
async def list_template_types(
    active_only: bool = Query(True, alias="activeOnly", description="Return only active template types"),
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session),
):
    """List template type lookup values for template creation/update."""
    logger.info(f"User {current_user} listing template types: active_only={active_only}")
    query = select(TemplateType)
    if active_only:
        query = query.where(TemplateType.is_active == True)
    query = query.order_by(TemplateType.sort_order.asc(), TemplateType.display_name.asc())
    result = await session.execute(query)
    return [TemplateTypeRead.from_orm(row) for row in result.scalars().all()]


@router.post("/", response_model=TemplateRead, status_code=status.HTTP_201_CREATED)
async def create_template(
    payload: TemplateCreate,
    current_user: User = Depends(require_superuser),
    session: AsyncSession = Depends(get_session)
):
    """
    Create a new template (Superuser only)

    - **template_name**: Name of the template
    - **template_description**: Optional description of the template
    - **primary_medical_context**: Primary medical context (e.g., "Use", "Ostomy Care", etc.)
    - **template**: JSON structure defining the template

    Returns the created template with ID and timestamps.
    """
    logger.info(f"User {current_user.id} creating template: {payload.template_name}")
    
    # Check if template name already exists
    existing = await session.scalar(
        select(Template).where(
            and_(
                Template.template_name == payload.template_name,
                Template.is_deleted == False
            )
        )
    )
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Template '{payload.template_name}' already exists"
        )

    selected_template_type = await _get_template_type_for_write(session, payload.template_type_id)
    
    template = Template(
        template_name=payload.template_name,
        template_description=payload.template_description,
        primary_medical_context=payload.primary_medical_context,
        template_type_id=selected_template_type.id,
        template=payload.template.model_dump(),
        is_active=payload.is_active,
        created_by=current_user.id,
        updated_by=current_user.id,
        trace_id=generate_trace_id()  # Generate trace_id for template lifecycle
    )

    session.add(template)
    await session.commit()  # Commit template first

    # Prepare created values for audit logging
    created_values = {
        'template_name': template.template_name,
        'template_description': template.template_description,
        'primary_medical_context': template.primary_medical_context,
        'template_type_id': template.template_type_id,
        'template_type_code': selected_template_type.code,
        'template': template.template,
        'version': template.version,
        'is_active': template.is_active
    }

    # Create audit log synchronously using template's trace_id
    try:
        await create_template_audit_log(
            current_user.id,
            'CREATE',
            template.template_id,
            session,
            None,  # No old values for creation
            created_values,  # Store the created template JSON
            template_status=template.is_active,  # Template status at creation
            trace_id=template.trace_id  # Use template's trace_id
        )
        await session.commit()  # Commit the audit log
        logger.info(f"Audit log created for template creation: {template.template_id} (trace: {template.trace_id})")
    except Exception as audit_error:
        logger.error(f"Failed to create audit log for template creation {template.template_id}: {audit_error}")
        await session.rollback()  # Rollback on audit failure

    # Sync template with AIDA external API (non-blocking)
    try:
        from app.services.aida_client import post_aida_template_sync
        
        # Map template to AIDA format
        aida_template = _map_template_to_aida_format(template, selected_template_type.code)
        
        # Enhanced logging for template sync API call
        logger.info("AIDA template sync API call started (CREATE)")
        logger.info(f"Template ID: {template.template_id}")
        logger.info(f"Template Name: {template.template_name}")
        logger.info(f"Template Status: {'Active' if template.is_active else 'Inactive'}")
        logger.info(f"AIDA Template Data: {aida_template}")
        
        print("=== AIDA Template Sync API Call (CREATE) ===")
        print(f"Template ID: {template.template_id}")
        print(f"Template Name: {template.template_name}")
        print(f"Template Status: {'Active' if template.is_active else 'Inactive'}")
        print(f"AIDA Template Data: {aida_template}")
        print("Calling AIDA template sync API...")
        
        # Call AIDA sync API
        result = await post_aida_template_sync(body={"templates": [aida_template]})
        
        # Enhanced logging for successful response
        logger.info("AIDA template sync API call successful (CREATE)")
        logger.info(f"Template ID: {template.template_id}")
        logger.info(f"Response: {result}")
        
        print("AIDA template sync API call successful (CREATE)")
        print(f"Template ID: {template.template_id}")
        print(f"Response: {result}")
        print("=== AIDA Template Sync Completed ===")
        
        logger.info(f"[AIDA] Template sync completed for template {template.template_id}")
        
    except Exception as aida_error:
        # Enhanced logging for error response
        logger.error("AIDA template sync API call failed (CREATE)")
        logger.error(f"Template ID: {template.template_id}")
        logger.error(f"Error Type: {type(aida_error).__name__}")
        logger.error(f"Error Details: {aida_error}")
        
        print("=== AIDA Template Sync API Call Failed (CREATE) ===")
        print(f"Template ID: {template.template_id}")
        print(f"Error Type: {type(aida_error).__name__}")
        print(f"Error Details: {aida_error}")
        print("=== End AIDA Template Sync Error ===")
        
        logger.warning(
            f"[AIDA] Failed to sync template {template.template_id}: {aida_error}"
        )
        # Don't raise - template operation already succeeded

    logger.info(f"Template created successfully: ID {template.template_id}")
    return _template_response_from_model(template, selected_template_type)


@router.get("/", response_model=TemplatePublicListResponse)
async def list_templates(
    pageNumber: Optional[int] = Query(None, ge=1, description="Page number (1-based)"),
    pageSize: Optional[int] = Query(None, ge=1, le=100, description="Number of items per page"),
    keyword: Optional[str] = Query(None, description="Search keyword for template name"),
    sortBy: Optional[Literal["template_name", "created_at", "updated_at"]] = Query(None, description="Field to sort by"),
    sortDesc: Optional[Literal["asc", "desc"]] = Query(None, description="Sort direction ('asc' or 'desc')"),
    isActive: Optional[bool] = Query(None, description="Filter by active status (true for active, false for inactive)"),
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Search and list templates with pagination, sorting and filtering (Authenticated users only)

    - **pageNumber**: Page number (1-based)
    - **pageSize**: Number of items per page
    - **keyword**: Search keyword for template name
    - **sortBy**: Field to sort by
    - **sortDesc**: Sort direction ('asc' or 'desc')
    - **isActive**: Filter by active status (true for active, false for inactive)

    Returns list of templates that match the search criteria.
    """
    logger.info(f"User {current_user} searching templates with params: pageNumber={pageNumber}, pageSize={pageSize}, keyword={keyword}, sortBy={sortBy}, sortDesc={sortDesc}, isActive={isActive}")

    # Build where clause
    where_conditions = [Template.is_deleted == False]
    if keyword:
        # Escape SQL wildcards to prevent unexpected behavior
        escape_char = '\\'
        escaped_keyword = (
            keyword
            .replace(escape_char, escape_char * 2)
            .replace('%', escape_char + '%')
            .replace('_', escape_char + '_')
        )
        where_conditions.append(Template.template_name.ilike(f"%{escaped_keyword}%", escape=escape_char))
    # Superusers can view all templates; normal users can only view superuser-created templates
    if current_user.role != UserRole.superuser:
        # Subquery to filter templates created by superusers only
        where_conditions.append(
            Template.created_by.in_(
                select(User.id).where(User.role == UserRole.superuser)
            )
        )

    if isActive is not None:
        where_conditions.append(Template.is_active == isActive)

    # Count total matching templates
    total_query = select(func.count(Template.template_id)).where(and_(*where_conditions))
    total = await session.scalar(total_query)

    # Build order by
    sort_field_map = {
        "template_name": "template_name",
        "created_at": "created_at",
        "updated_at": "updated_at",
    }
    sort_field = sort_field_map.get(sortBy, "template_name")
    sort_column = getattr(Template, sort_field)
    order_by = desc(sort_column) if sortDesc and sortDesc.lower() == "desc" else asc(sort_column)

    # Calculate offset
    offset = ((pageNumber or 1) - 1) * pageSize if pageSize else 0

    # Build query with user joins and apply filters
    templates_query = _build_template_with_users_query(and_(*where_conditions))
    templates_query = templates_query.order_by(order_by).offset(offset).limit(pageSize)

    # Execute query and process results
    result = await session.execute(templates_query)
    rows = result.all()

    # Construct TemplatePublicRead objects
    templates = []
    for row in rows:
        template, created_by_name, updated_by_name, template_type = row
        template_read = TemplatePublicRead.from_orm(template)
        template_read.created_by_name = created_by_name
        template_read.updated_by_name = updated_by_name
        _apply_template_type_to_response(template_read, template_type)
        templates.append(template_read)

    return TemplatePublicListResponse(
        total=total or 0,
        templates=templates
    )


@router.get("/{template_id}", response_model=TemplateRead)
async def get_template(
    template_id: int,
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get a specific template by ID (Available to all authenticated users)
    
    Returns template details if it exists and is not deleted.
    """
    logger.info(f"User {current_user} fetching template {template_id}")
    
    # Build query for single template with user joins
    template_filter = and_(Template.template_id == template_id, Template.is_deleted == False)
    query = _build_template_with_users_query(template_filter)

    # Execute query
    result = await session.execute(query)
    row = result.first()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template not found"
        )
    
    template = row[0]
    
    # Superusers can view all templates; normal users can only view superuser-created templates
    if current_user.role != UserRole.superuser:
        # Check if the template creator is a superuser
        creator_role = await session.scalar(
            select(User.role).where(User.id == template.created_by)
        )
        if creator_role != UserRole.superuser:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this template"
            )

    # Create TemplateRead object using helper function
    return _create_template_read_from_row(row)


@router.get("/audit/{audit_id}")
async def get_audit_changes_by_id(
    audit_id: int,
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get audit changes for a specific audit record by audit ID (Available to all authenticated users)

    This is the optimized endpoint that fetches audit data by primary key (audit_id).
    Returns the changes array from the specified audit record.
    
    **Parameters:**
    - **audit_id**: The ID of the audit record to retrieve
    
    **Returns:**
    - Array of changes with frontend-friendly fields
    - Empty array if no changes found
    """
    logger.info(f"User {current_user} accessing audit changes for audit ID {audit_id}")

    try:
        # Direct lookup by primary key (most efficient)
        audit_record = await session.scalar(
            select(TemplateAudit).where(TemplateAudit.id == audit_id)
        )
        
        if not audit_record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Audit record not found"
            )
            
        if current_user.role != UserRole.superuser and audit_record.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this audit record"
            )

        # Get changes from the audit record
        changes = audit_record.changes

        if not changes or not isinstance(changes, list):
            logger.info(f"User {current_user} found no changes in audit record {audit_id}")
            return []

        # Filter out version field changes
        filtered_changes = [
            change for change in changes
            if change.get('field') != 'version'
        ]

        logger.info(f"User {current_user} retrieved {len(filtered_changes)} changes from audit {audit_id} (filtered from {len(changes)})")
        
        return filtered_changes

    except HTTPException:
        # Re-raise HTTP exceptions (like 404) as-is
        raise
    except Exception as e:
        logger.error(f"Failed to fetch audit changes for audit ID {audit_id} by user {current_user}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve audit changes"
        )


@router.put("/{template_id}", response_model=TemplateRead)
async def update_template(
    template_id: int,
    payload: TemplateUpdate,
    current_user: User = Depends(require_superuser),
    session: AsyncSession = Depends(get_session)
):
    """
    Update an existing template (Superuser only)

    - **template_name**: New name (optional)
    - **template_description**: New description (optional)
    - **primary_medical_context**: New primary medical context (optional)
    - **template**: New JSON structure (optional)

    Returns the updated template.
    """
    template = await session.scalar(
        select(Template).where(
            and_(
                Template.template_id == template_id,
                Template.is_deleted == False
            )
        )
    )

    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template not found"
        )

    
    logger.info(f"User {current_user.id} updating template {template_id}")
    old_template_type = await _get_template_type_for_template(session, template)
    
    # Store old values for audit logging
    old_values = {
        'template_name': template.template_name,
        'template_description': template.template_description,
        'primary_medical_context': template.primary_medical_context,
        'template_type_id': template.template_type_id,
        'template_type_code': old_template_type.code,
        'template': template.template,
        'version': template.version,
        'is_active': template.is_active
    }

    # Update fields if provided 
    if payload.template_name is not None:
        # Check if new name conflicts
        existing = await session.scalar(
            select(Template).where(
                and_(
                    Template.template_name == payload.template_name,
                    Template.template_id != template_id,
                    Template.is_deleted == False
                )
            )
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Template '{payload.template_name}' already exists"
            )
        template.template_name = payload.template_name

    if payload.template_description is not None:
        template.template_description = payload.template_description

    if payload.primary_medical_context is not None:
        template.primary_medical_context = payload.primary_medical_context

    selected_template_type = old_template_type
    if payload.template_type_id is not None and payload.template_type_id != template.template_type_id:
        selected_template_type = await _get_template_type_for_write(session, payload.template_type_id)
        template.template_type_id = selected_template_type.id
        template.version += 1

    if payload.template is not None:
        template.template = payload.template.model_dump()
        # Increment version when template JSON is updated
        template.version += 1

    if payload.is_active is not None:
        template.is_active = payload.is_active

    # Set updated_by to the current user
    template.updated_by = current_user.id

    # Update timestamp explicitly for PostgreSQL
    template.updated_at = datetime.now(timezone.utc)

    # Prepare new values for audit logging
    new_values = {
        'template_name': template.template_name,
        'template_description': template.template_description,
        'primary_medical_context': template.primary_medical_context,
        'template_type_id': template.template_type_id,
        'template_type_code': selected_template_type.code,
        'template': template.template,
        'version': template.version,
        'is_active': template.is_active
    }

    # Create audit log in the same transaction as template update
    await create_template_audit_log(
        current_user.id,
        'UPDATE',
        template.template_id,
        session,
        old_values,  # Store the previous template JSON
        new_values,  # Store the new template JSON for diff computation
        template_status=template.is_active,  # Template status after update
        trace_id=template.trace_id  # Use template's consistent trace_id
    )

    # Commit both template update and audit log atomically
    await session.commit()
    logger.info(f"Template {template_id} updated successfully with audit logging")

    # Sync template with AIDA external API (non-blocking)
    try:
        from app.services.aida_client import post_aida_template_sync, AIDATemplateNotFoundError
        
        # Map template to AIDA format
        aida_template = _map_template_to_aida_format(template, selected_template_type.code)
        
        # Enhanced logging for template sync API call
        logger.info("AIDA template sync API call started (UPDATE)")
        logger.info(f"Template ID: {template.template_id}")
        logger.info(f"Template Name: {template.template_name}")
        logger.info(f"Template Status: {'Active' if template.is_active else 'Inactive'}")
        logger.info(f"AIDA Template Data: {aida_template}")
        
        print("=== AIDA Template Sync API Call (UPDATE) ===")
        print(f"Template ID: {template.template_id}")
        print(f"Template Name: {template.template_name}")
        print(f"Template Status: {'Active' if template.is_active else 'Inactive'}")
        print(f"AIDA Template Data: {aida_template}")
        print("Calling AIDA template sync API...")
        
        # Call AIDA sync API
        result = await post_aida_template_sync(body={"templates": [aida_template]})
        
        # Enhanced logging for successful response
        logger.info("AIDA template sync API call successful (UPDATE)")
        logger.info(f"Template ID: {template.template_id}")
        logger.info(f"Response: {result}")
        
        print("AIDA template sync API call successful (UPDATE)")
        print(f"Template ID: {template.template_id}")
        print(f"Response: {result}")
        print("=== AIDA Template Sync Completed ===")
        
        logger.info(f"[AIDA] Template sync completed for template {template.template_id}")
        
    except AIDATemplateNotFoundError as not_found_error:
        # Template doesn't exist in AIDA - this is expected for new templates or deleted templates
        # Enhanced logging for template not found
        logger.info("AIDA template not found (UPDATE)")
        logger.info(f"Template ID: {template.template_id}")
        logger.info("Message: Template not found in AIDA system. This is expected for new templates.")
        
        print("=== AIDA Template Not Found (UPDATE) ===")
        print(f"Template ID: {template.template_id}")
        print("Message: Template not found in AIDA system. This is expected for new templates.")
        print("=== End AIDA Template Not Found ===")
        
        logger.info(
            f"[AIDA] Template {template.template_id} not found in AIDA system. "
            f"This is expected if the template was never synced to AIDA or was deleted there. "
            f"Template operation succeeded locally."
        )
        # Don't raise - template operation already succeeded
    except Exception as aida_error:
        # Enhanced logging for error response
        logger.error("AIDA template sync API call failed (UPDATE)")
        logger.error(f"Template ID: {template.template_id}")
        logger.error(f"Error Type: {type(aida_error).__name__}")
        logger.error(f"Error Details: {aida_error}")
        
        print("=== AIDA Template Sync API Call Failed (UPDATE) ===")
        print(f"Template ID: {template.template_id}")
        print(f"Error Type: {type(aida_error).__name__}")
        print(f"Error Details: {aida_error}")
        print("=== End AIDA Template Sync Error ===")
        
        logger.warning(
            f"[AIDA] Failed to sync template {template.template_id}: {aida_error}"
        )
        # Don't raise - template operation already succeeded

    return _template_response_from_model(template, selected_template_type)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(
    template_id: int,
    current_user: User = Depends(require_superuser),
    session: AsyncSession = Depends(get_session)
):
    """
    Soft delete a template (Superuser only)
    
    Sets is_deleted flag to True instead of permanently deleting.
    Files linked to this template will retain the link.
    """
    template = await session.scalar(
        select(Template).where(
            and_(
                Template.template_id == template_id,
                Template.is_deleted == False
            )
        )
    )

    if not template:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template not found"
        )

    
    logger.info(f"User {current_user.id} deleting template {template_id}")
    selected_template_type = await _get_template_type_for_template(session, template)
    
    # Store old values for audit logging before deletion
    old_values = {
        'template_name': template.template_name,
        'template_description': template.template_description,
        'primary_medical_context': template.primary_medical_context,
        'template_type_id': template.template_type_id,
        'template_type_code': selected_template_type.code,
        'template': template.template,
        'version': template.version,
        'is_active': template.is_active,
        'is_deleted': template.is_deleted
    }

    template.is_deleted = True  # Mark for deletion

    # Create audit log in the same transaction as template deletion
    await create_template_audit_log(
        current_user.id,
        'DELETE',
        template.template_id,
        session,
        old_values,  # Store the template JSON before deletion
        template_status=bool(old_values.get('is_active', False)),  # Template status before deletion
        trace_id=template.trace_id  # Use template's consistent trace_id
    )

    # Commit both template deletion and audit log atomically
    await session.commit()
    logger.info(f"Template {template_id} soft deleted successfully")
    return None
