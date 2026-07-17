"""
LLM Service Module
Provides configurable LLM providers (Ollama, vLLM, etc.)

All providers inherit from LlamaService to get high-level methods:
- extract_with_context()
- merge_batch_results()
- validate_extraction()
- extract_structured_data()
"""
from app.services.llm.factory import LLMServiceFactory, get_llm_service
from app.services.llm.ollama_provider import OllamaLLMService
from app.services.llm.vllm_provider import VLLMLLMService

__all__ = [
    "LLMServiceFactory",
    "get_llm_service",
    "OllamaLLMService",
    "VLLMLLMService",
]
