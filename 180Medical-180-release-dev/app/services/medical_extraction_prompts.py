from app.prompts.registry import get_medical_extraction_prompt

# This file now acts as a bridge to the new registry system
# Existing imports in other files will continue to work without changes
__all__ = ['get_medical_extraction_prompt']
