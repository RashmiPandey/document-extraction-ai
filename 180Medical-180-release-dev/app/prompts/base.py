from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class ExtractionPrompt(ABC):
    """Base interface for all extraction prompt versions"""

    @abstractmethod
    def get_prompt(
        self,
        template: Dict[str, Any],
        new_pages_text: str,
        context_section: str,
        current_page_range: str,
        total_pages: int,
        template_fields_text: Optional[str] = None,
        template_context: Optional[str] = None,
    ) -> str:
        """Generate the extraction prompt

        Args:
            template: Template structure (category dict or field dict)
            new_pages_text: OCR text from current batch
            context_section: Cumulative context section
            current_page_range: e.g. "1-3"
            total_pages: Total pages in document
            template_fields_text: (legacy v1/v2) Comma-separated field names
            template_context: (v2.7/dv1) Template-level domain context
        """
        pass
