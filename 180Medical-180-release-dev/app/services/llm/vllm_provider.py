import logging
import time
from typing import Optional

# Import LlamaService which has all the high-level extraction methods
from app.services.llama_service import LlamaService
from app.services.observability import observability, current_trace_context

logger = logging.getLogger(__name__)


class VLLMLLMService(LlamaService):
    """
    vLLM provider implementation
    Uses OpenAI-compatible API format: POST /v1/chat/completions
    Configuration values should be provided by factory from settings
    
    Note: Requires 'openai' package to be installed
    """
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 600,
        **kwargs
    ):
        """
        Initialize vLLM service
        
        Args:
            base_url: vLLM API URL with /v1 suffix (provided by factory from settings)
            model: Model name (provided by factory from settings)
            timeout: Request timeout in seconds
        """
        super().__init__(base_url=base_url, model=model, timeout=timeout)
        
        # Import OpenAI SDK (lazy import to avoid dependency if not using vLLM)
        try:
            from openai import AsyncOpenAI
            self.AsyncOpenAI = AsyncOpenAI
        except ImportError:
            raise ImportError(
                "OpenAI SDK is required for vLLM provider. "
                "Install it with: pip install openai"
            )
        
        # Initialize Async OpenAI client pointed at vLLM server
        self.client = self.AsyncOpenAI(
            base_url=self.base_url,
            api_key="EMPTY",  # vLLM doesn't require real API key
            timeout=self.timeout
        )

    def get_provider_name(self) -> str:
        return "vllm"
    
    def requires_api_key(self) -> bool:
        return False  # vLLM doesn't need API key
    
    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        reference_output: Optional[str] = None
    ) -> str:
        """
        Generate text using vLLM's OpenAI-compatible API
        """
        # Start Langfuse tracing
        trace_id = observability.get_current_trace_id()
        session_id = observability.get_session_context()
        span = None
        
        if observability.client:
            try:
                lf_trace = current_trace_context.get()
                gen_kwargs = dict(
                    name=f"{self.get_provider_name()}_generation",
                    model=self.model,
                    input={
                        "prompt": prompt,
                        "system_prompt": system_prompt,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "model": self.model
                    },
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id,
                        "provider": self.get_provider_name(),
                        "model": self.model,
                        "base_url": self.base_url,
                        "timeout": self.timeout,
                        "type": "llm_call",
                        "prompt_length": len(prompt),
                        "prompt_preview": prompt[:1000] + "..." if len(prompt) > 1000 else prompt,
                        "temperature": temperature,
                        "max_tokens": max_tokens
                    }
                )
                
                if lf_trace is not None:
                    span = lf_trace.generation(**gen_kwargs)
                else:
                    gen_kwargs["session_id"] = session_id
                    standalone_trace = observability.client.trace(name=f"{self.get_provider_name()}_standalone", session_id=session_id)
                    span = standalone_trace.generation(**gen_kwargs)
                
                logger.info(f"[{self.get_provider_name().upper()}] Generating with model: {self.model}")
                
            except Exception as e:
                logger.warning(f"Failed to start Langfuse tracing: {e}")
        
        start_time = time.time()
        try:
            # Build messages in OpenAI format
            messages = []
            
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            
            messages.append({"role": "user", "content": prompt})
            
            # Call vLLM using OpenAI SDK
            logger.debug(f"[{self.get_provider_name().upper()}] Calling {self.base_url}")
            
            # Use native async client for better performance
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens
            )

            # Extract response
            # Guard against malformed/empty provider responses.
            choices = getattr(response, "choices", None) or []
            if not choices:
                response_id = getattr(response, "id", "unknown")
                response_model = getattr(response, "model", self.model)
                error_msg = (
                    "VLLM_EMPTY_CHOICES: provider returned no completion choices "
                    f"(response_id={response_id}, model={response_model}, base_url={self.base_url})"
                )
                logger.error(f"[{self.get_provider_name().upper()}] {error_msg}")
                raise RuntimeError(error_msg)

            first_choice = choices[0]
            content = first_choice.message.content
            if content is None:
                response_id = getattr(response, "id", "unknown")
                response_model = getattr(response, "model", self.model)
                finish_reason = getattr(first_choice, "finish_reason", None)
                error_msg = (
                    "VLLM_EMPTY_CONTENT: first choice content is None "
                    f"(response_id={response_id}, model={response_model}, finish_reason={finish_reason}, base_url={self.base_url})"
                )
                logger.warning(f"[{self.get_provider_name().upper()}] {error_msg}")
                raise RuntimeError(error_msg)
            generated_text = content.strip()
            
            # Get token usage
            prompt_tokens = response.usage.prompt_tokens if response.usage else 0
            response_tokens = response.usage.completion_tokens if response.usage else 0
            total_tokens = response.usage.total_tokens if response.usage else 0
            
            duration_ms = int((time.time() - start_time) * 1000)
            logger.info(f"[{self.get_provider_name().upper()}] Generation complete: {total_tokens} tokens in {duration_ms}ms")
            
            # Update Langfuse span
            if span and observability.client:
                try:
                    # Record evaluation scores if reference provided
                    observability.update_llm_call_scores(
                        span=span,
                        component=self.get_provider_name(),
                        input_text=prompt,
                        output_text=generated_text,
                        reference_output=reference_output
                    )
                    
                    span.update(
                        usage={
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": response_tokens,
                            "total_tokens": total_tokens
                        },
                        metadata={
                            "success": True,
                            "duration_ms": duration_ms
                        }
                    )
                    
                    if trace_id:
                        observability.client.score(trace_id=trace_id, name="llm_prompt_tokens", value=prompt_tokens)
                        observability.client.score(trace_id=trace_id, name="llm_response_tokens", value=response_tokens)
                        observability.client.score(trace_id=trace_id, name="llm_total_tokens", value=total_tokens)
                    
                except Exception as e:
                    logger.warning(f"Failed to update Langfuse span: {e}")
            
            return generated_text
            
        except Exception as e:
            logger.error(f"[{self.get_provider_name().upper()}] Error: {str(e)}")
            if span:
                try:
                    span.update(output={"error": str(e), "success": False})
                except Exception as span_error:
                    logger.warning(f"Failed to update span: {span_error}")
            raise Exception(f"{self.get_provider_name().upper()} generation failed: {str(e)}")
            
        finally:
            if span:
                try:
                    span.end()
                except Exception as e:
                    logger.warning(f"Failed to end span: {e}")
