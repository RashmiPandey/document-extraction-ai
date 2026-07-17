"""
doc_classify_registry.py
─────────────────────────
Prompt version registry for the doc_classify template flow.

This registry is intentionally separate from the default-template PromptRegistry
(app/prompts/registry.py) so that the two flows can evolve their prompts
independently without interfering with each other.

Versioning scheme:
  dc1 — initial version (prompt extracted from doc_classify_service.py)
  dc2 — next version when the prompt is updated
  dc3 — ...and so on

The active version is controlled by the DOC_CLASSIFY_PROMPT_VERSION env var
(surfaced via settings.doc_classify_prompt_version, default: "dc1").

Usage:
    from app.prompts.doc_classify_registry import DocClassifyPromptRegistry
    from app.core.config import settings

    prompt_cls = DocClassifyPromptRegistry.get(settings.doc_classify_prompt_version)
    system_prompt = prompt_cls.SYSTEM_PROMPT_TEMPLATE.format(type_list=type_list)
    user_prompt   = prompt_cls.USER_PROMPT_TEMPLATE.format(
        total_pages=total_pages, full_text=full_text
    )
"""

import logging
from typing import Dict, Type

from app.prompts.versions.doc_classify_dc1 import DocClassifyDC1
from app.prompts.versions.doc_classify_dc2 import DocClassifyDC2

logger = logging.getLogger(__name__)

# ── Version catalogue ──────────────────────────────────────────────────────────
# Add new entries here as new prompt versions are introduced.
# Keys must be lowercase and match the DOC_CLASSIFY_PROMPT_VERSION env value.
_DC_FALLBACK_VERSION = "dc1"

_DC_VERSIONS: Dict[str, Type] = {
    "dc1": DocClassifyDC1,
    "dc2": DocClassifyDC2,
    # "dc3": DocClassifyDC3,   ← register future versions here
}


class DocClassifyPromptRegistry:
    """
    Registry for doc_classify prompt versions.

    All registered versions must expose two class-level string attributes:
      - SYSTEM_PROMPT_TEMPLATE  (accepts {type_list} placeholder)
      - USER_PROMPT_TEMPLATE    (accepts {total_pages} and {full_text} placeholders)
    """

    @classmethod
    def get(cls, version: str) -> Type:
        """
        Resolve a prompt class by version string.

        Args:
            version: Version identifier, e.g. "dc1", "dc2".
                     Case-insensitive. Falls back to dc1 if unknown.

        Returns:
            The prompt class (not an instance) for the requested version.
        """
        normalised = (version or _DC_FALLBACK_VERSION).strip().lower()

        if normalised not in _DC_VERSIONS:
            logger.warning(
                "[DOC_CLASSIFY_REGISTRY] Unknown prompt version '%s' — "
                "falling back to '%s'. "
                "Check DOC_CLASSIFY_PROMPT_VERSION in your .env file.",
                version,
                _DC_FALLBACK_VERSION,
            )
            normalised = _DC_FALLBACK_VERSION

        prompt_cls = _DC_VERSIONS[normalised]
        logger.info(
            "[DOC_CLASSIFY_REGISTRY] Resolved prompt version '%s' → %s",
            normalised,
            prompt_cls.__name__,
        )
        return prompt_cls

    @classmethod
    def available_versions(cls) -> list:
        """Return a sorted list of all registered doc_classify prompt versions."""
        return sorted(_DC_VERSIONS.keys())
