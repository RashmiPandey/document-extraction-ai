"""
LLM Service Factory
Creates the appropriate LLM provider based on configuration
"""
import logging
import threading
from typing import Optional, Dict, Any

from app.core.config import settings
from app.services.llama_service import LlamaService
from app.services.llm.ollama_provider import OllamaLLMService
from app.services.llm.vllm_provider import VLLMLLMService
from app.services.observability import observability

logger = logging.getLogger(__name__)


class LLMServiceFactory:
    """
    Factory for creating LLM service instances based on configuration
    with Langfuse tracing integration
    """

    _instance: Optional[LlamaService] = None
    _lock = threading.Lock()  # Thread-safe singleton pattern

    @classmethod
    def create(
        cls,
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
        api_key: Optional[str] = None,
        session_id: Optional[str] = None,
        trace_id: Optional[str] = None
    ) -> LlamaService:
        """
        Create LLM service instance based on provider type with Langfuse tracing

        Args:
            provider: Provider name ("ollama", "vllm", etc.) - defaults to settings.llm_provider
            base_url: API base URL - defaults to settings.llm_base_url
            model: Model name - defaults to settings.llm_model
            timeout: Request timeout - defaults to 600
            api_key: API key (if required) - defaults to settings.llm_api_key
            session_id: Session ID for tracing (optional)
            trace_id: Trace ID for tracing (optional)

        Returns:
            Configured LLM service instance (inherits from LlamaService)

        Raises:
            ValueError: If provider is not supported
        """
        # Use settings as defaults
        provider = provider or settings.llm_provider or "ollama"
        base_url = base_url or settings.llm_base_url
        model = model or settings.llm_model
        timeout = timeout or getattr(settings, "llm_timeout", 600)
        api_key = api_key or settings.llm_api_key

        provider = provider.lower()
        trace_id = trace_id or observability.get_current_trace_id()
        session_id = session_id or observability.generate_session_id()

        logger.info(f"Creating LLM service: provider={provider}, model={model}, base_url={base_url}")

        # Map provider to implementation
        if provider == "ollama":
            service = OllamaLLMService(
                base_url=base_url,
                model=model,
                timeout=timeout
            )

        elif provider == "vllm":
            service = VLLMLLMService(
                base_url=base_url,
                model=model,
                timeout=timeout
            )

        else:
            raise ValueError(
                f"Unsupported LLM provider: {provider}. "
                f"Supported providers: ollama, vllm"
            )

        # Validate configuration (method exists in LlamaService)
        if hasattr(service, 'validate_config') and not service.validate_config():
            raise ValueError(f"Invalid configuration for {provider} provider")

        return service

    @classmethod
    def get_singleton(cls, **kwargs) -> LlamaService:
        """
        Get or create singleton instance of LLM service (thread-safe)
        with optional tracing parameters

        Args:
            **kwargs: Additional parameters for create method

        Returns:
            Singleton LLM service instance
        """
        # First check (without lock) for performance
        if cls._instance is None:
            # Acquire lock only if instance doesn't exist
            with cls._lock:
                # Second check (with lock) to ensure only one instance is created
                if cls._instance is None:
                    cls._instance = cls.create(**kwargs)
                    logger.info(f"Created singleton LLM service: {cls._instance.get_provider_name()}")

        return cls._instance

    @classmethod
    def reset_singleton(cls):
        """
        Reset the singleton instance (useful for testing or config changes)
        """
        cls._instance = None
        logger.info("Reset LLM service singleton")


# Convenience function for getting LLM service with tracing
def get_llm_service(
    provider: Optional[str] = None,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    **kwargs
) -> LlamaService:
    """
    Convenience function to get LLM service with Langfuse tracing

    Args:
        provider: Provider name (optional, uses settings if not provided)
        session_id: Session ID for tracing (optional)
        trace_id: Trace ID for tracing (optional)
        **kwargs: Additional configuration parameters

    Returns:
        Configured LLM service instance with tracing
    """
    return LLMServiceFactory.create(
        provider=provider,
        session_id=session_id,
        trace_id=trace_id,
        **kwargs
    )
