import logging
import time
from typing import Optional
import httpx

# Import LlamaService which has all the high-level extraction methods
from app.services.llama_service import LlamaService
from app.services.observability import observability, current_trace_context

logger = logging.getLogger(__name__)


class OllamaLLMService(LlamaService):
    """
    Ollama provider implementation
    Uses Ollama's custom API format: POST /api/generate
    Configuration values should be provided by factory from settings
    """
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 600,
        **kwargs
    ):
        """
        Initialize Ollama LLM service
        
        Args:
            base_url: Ollama API URL (provided by factory from settings)
            model: Model name (provided by factory from settings)
            timeout: Request timeout in seconds
        """
        super().__init__(base_url=base_url, model=model, timeout=timeout)
        self.generate_url = f"{self.base_url}/api/generate"
    
    def get_provider_name(self) -> str:
        return "ollama"
    
    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        reference_output: Optional[str] = None
    ) -> str:
        """
        Generate text using Ollama API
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
            # Prepare Ollama-specific payload
            payload = {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": temperature,
                    "num_predict": max_tokens,
                }
            }
            
            if system_prompt:
                payload["system"] = system_prompt
            
            # Make API call
            logger.debug(f"[{self.get_provider_name().upper()}] Calling {self.generate_url}")
            
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.generate_url,
                    json=payload
                )
                
                response.raise_for_status()
                result = response.json()
                
                response_text = result.get('response', '')
                if response_text is None:
                    logger.warning("Received None response from Ollama")
                    raise Exception("Ollama returned None response")
                generated_text = response_text.strip()
                
                # Get token counts from Ollama response
                prompt_tokens = result.get('prompt_eval_count', 0)
                response_tokens = result.get('eval_count', 0)
                total_tokens = prompt_tokens + response_tokens
                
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
                
        except httpx.TimeoutException:
            logger.error(f"[{self.get_provider_name().upper()}] API timeout")
            if span:
                try:
                    span.update(output={"error": "timeout", "success": False})
                except Exception as e:
                    logger.warning(f"Failed to update span: {e}")
            raise Exception("LLM generation timed out")
            
        except httpx.HTTPError as e:
            logger.error(f"[{self.get_provider_name().upper()}] HTTP error: {str(e)}")
            if span:
                try:
                    span.update(output={"error": str(e), "success": False})
                except Exception as span_error:
                    logger.warning(f"Failed to update span: {span_error}")
            raise Exception(f"LLM API error: {str(e)}")
            
        except Exception as e:
            logger.error(f"[{self.get_provider_name().upper()}] Error: {str(e)}")
            if span:
                try:
                    span.update(output={"error": str(e), "success": False})
                except Exception as span_error:
                    logger.warning(f"Failed to update span: {span_error}")
            raise
            
        finally:
            if span:
                try:
                    span.end()
                except Exception as e:
                    logger.warning(f"Failed to end span: {e}")

