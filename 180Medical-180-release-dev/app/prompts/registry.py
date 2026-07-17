import os
import logging
from typing import Dict, Any
from app.prompts.base import ExtractionPrompt
from app.prompts.versions.medical_extraction_v1 import MedicalExtractionV1
from app.prompts.versions.medical_extraction_v2 import MedicalExtractionV2
from app.prompts.versions.medical_extraction_v2_1 import MedicalExtractionV2_1
from app.prompts.versions.medical_extraction_v2_2 import MedicalExtractionV2_2
from app.prompts.versions.medical_extraction_v2_3 import MedicalExtractionV2_3
from app.prompts.versions.medical_extraction_v2_4 import MedicalExtractionV2_4
from app.prompts.versions.medical_extraction_v2_5 import MedicalExtractionV2_5
from app.prompts.versions.medical_extraction_v2_6 import MedicalExtractionV2_6
from app.prompts.versions.medical_extraction_v2_7 import MedicalExtractionV2_7
from app.prompts.versions.medical_extraction_v3 import MedicalExtractionV3
from app.prompts.versions.medical_extraction_dv1 import MedicalExtractionDV1

logger = logging.getLogger(__name__)

class PromptRegistry:
    """
    Registry for managing extraction prompt versions.
    Allows dynamic switching between prompt strategies.
    """
    
    _versions = {
        "v1": MedicalExtractionV1,
        "v2": MedicalExtractionV2,
        "v2.1": MedicalExtractionV2_1,
        "v2.2": MedicalExtractionV2_2,
        "v2.3": MedicalExtractionV2_3,
        "v2.4": MedicalExtractionV2_4,
        "v2.5": MedicalExtractionV2_5,
        "v2.6": MedicalExtractionV2_6,
        "v2.7": MedicalExtractionV2_7,
        "v3": MedicalExtractionV3,
        "dv1": MedicalExtractionDV1
    }
    
    @classmethod
    def get_prompt_class(cls, version: str = None) -> ExtractionPrompt:
        """
        Get the prompt class for the specified version.
        Defaults to 'v4' if not specified.
        V5 available for testing (compressed, few-shot examples).
        """
        if not version:
            version = os.getenv("PROMPT_VERSION", "v4")
            
        version = version.lower()
        
        if version not in cls._versions:
            logger.warning(f"Unknown prompt version '{version}', falling back to 'v2'")
            version = "v2"
            
        logger.info(f"Using extraction prompt version: {version}")
        return cls._versions[version]()

def get_medical_extraction_prompt(
    template: Dict[str, Any],
    new_pages_text: str,
    context_section: str,
    current_page_range: str,
    total_pages: int,
    template_fields_text: str = None,  # For older versions (v1, v2, v2.1)
    template_context: str = None,  # For v2.2+, v2.7, dv1
    prompt_version: str = None,  # Optional per-document override
) -> str:
    """
    Facade function to maintain backward compatibility with existing code.
    Delegates to the configured prompt version.
    
    Passes both template_fields_text and template_context as kwargs.
    Each prompt version uses the one it needs and ignores the other.
    """
    prompt_strategy = PromptRegistry.get_prompt_class(version=prompt_version)
    
    return prompt_strategy.get_prompt(
        template=template,
        new_pages_text=new_pages_text,
        context_section=context_section,
        current_page_range=current_page_range,
        total_pages=total_pages,
        template_fields_text=template_fields_text,
        template_context=template_context,
    )
