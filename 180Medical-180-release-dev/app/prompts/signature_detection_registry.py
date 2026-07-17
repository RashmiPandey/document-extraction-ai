"""
signature_detection_registry.py
───────────────────────────────
Prompt version registry for the signature_detection Stage 2 visual scan.

Versioning scheme:
  sd1 — initial version (exact prompt from SignatureDetection microservice)
  sd2 — next version when the prompt is updated
  ...

Active version is controlled by SIGNATURE_DETECTION_PROMPT_VERSION env var
(default: "sd1").

Usage:
    from app.prompts.signature_detection_registry import SignatureDetectionPromptRegistry
    from app.core.config import settings

    prompt = SignatureDetectionPromptRegistry.get_prompt(settings.signature_detection_prompt_version)
    # prompt is a plain string — send directly to vision model
"""

import logging
from typing import Dict, Protocol, Type, runtime_checkable

from app.prompts.versions.signature_detection_sd1 import SignatureDetectionSD1
from app.prompts.versions.signature_detection_sd2 import SignatureDetectionSD2
from app.prompts.versions.signature_detection_sd3 import SignatureDetectionSD3

logger = logging.getLogger(__name__)

@runtime_checkable
class SignatureDetectionPromptClass(Protocol):
    """Protocol ensuring every registered prompt class exposes PROMPT: str."""
    PROMPT: str

_SD_FALLBACK_VERSION = "sd1"

_SD_VERSIONS: Dict[str, Type[SignatureDetectionPromptClass]] = {
    "sd1": SignatureDetectionSD1,
    "sd2": SignatureDetectionSD2,
    "sd3": SignatureDetectionSD3,
}


class SignatureDetectionPromptRegistry:
    """
    Registry for signature_detection visual scan prompt versions.

    Each registered class must expose a class-level string attribute:
      - PROMPT  (the full prompt string sent to the vision model)
    """

    @classmethod
    def get_prompt(cls, version: str) -> str:
        """
        Resolve and return the prompt string for the given version.
        Falls back to sd1 if unknown version is requested.
        """
        normalised = (version or _SD_FALLBACK_VERSION).strip().lower()
        if normalised not in _SD_VERSIONS:
            logger.warning(
                "[SIGNATURE_DETECTION_REGISTRY] Unknown prompt version '%s' — "
                "falling back to '%s'. Check SIGNATURE_DETECTION_PROMPT_VERSION in .env.",
                version, _SD_FALLBACK_VERSION,
            )
            normalised = _SD_FALLBACK_VERSION

        prompt_cls = _SD_VERSIONS[normalised]
        if not hasattr(prompt_cls, "PROMPT"):
            raise AttributeError(
                f"[SIGNATURE_DETECTION_REGISTRY] Prompt class {prompt_cls.__name__!r} "
                f"does not expose a 'PROMPT' attribute. Check class definition."
            )
        logger.info(
            "[SIGNATURE_DETECTION_REGISTRY] Resolved prompt version '%s' → %s",
            normalised, prompt_cls.__name__,
        )
        return prompt_cls.PROMPT

    @classmethod
    def available_versions(cls) -> list:
        return sorted(_SD_VERSIONS.keys())
