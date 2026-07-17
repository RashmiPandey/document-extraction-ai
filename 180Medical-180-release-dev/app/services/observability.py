"""
COMPREHENSIVE LANGFUSE OBSERVABILITY INTEGRATION

This single file provides complete Langfuse integration across the entire application:
- HTTP request tracing with middleware
- Session context propagation
- FastAPI endpoint tracing
- Celery task tracing
- LangGraph workflow tracing
- Audit log correlation
- Performance monitoring

Usage:
1. Import and initialize in main.py
2. Add middleware to FastAPI app
3. Use decorators/context managers in endpoints
4. Integrate with Celery tasks and LangGraph

Configuration (environment variables):
- LANGFUSE_SECRET_KEY: Langfuse secret key
- LANGFUSE_PUBLIC_KEY: Langfuse public key
- LANGFUSE_BASE_URL: Langfuse host URL (default: https://us.cloud.langfuse.com)
- LANGFUSE_TTL_DAYS: Data retention in days (default: 90)
"""

import os
import time
import uuid
import logging
import functools
import inspect
from contextvars import ContextVar
from typing import Dict, Any, Optional, List, Callable
from contextlib import contextmanager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
import httpx

try:
    from langfuse import Langfuse
    import nltk
    from nltk.translate.bleu_score import sentence_bleu, SmoothingFunction
    from rouge_score import rouge_scorer
    from fastapi import Request, Response
    from starlette.middleware.base import BaseHTTPMiddleware
except ImportError as e:
    raise ImportError(f"Required packages not installed. Install: langfuse, nltk, rouge-score, fastapi. Error: {e}")

logger = logging.getLogger(__name__)

# Context variables for distributed tracing
trace_id_context: ContextVar[Optional[str]] = ContextVar('trace_id', default=None)
session_id_context: ContextVar[Optional[str]] = ContextVar('session_id', default=None)
parent_span_id_context: ContextVar[Optional[str]] = ContextVar('parent_span_id', default=None)
# Holds the active StatefulTraceClient so child decorators can create child spans from it
current_trace_context: ContextVar[Optional[Any]] = ContextVar('current_trace', default=None)


@dataclass
class LLMCallMetrics:
    """Metrics collected for LLM calls"""
    input_length: int
    output_length: int
    token_count: int
    processing_time_ms: int
    success_score: float
    bleu_score: Optional[float] = None
    rouge1_score: Optional[float] = None
    rouge2_score: Optional[float] = None
    rougeL_score: Optional[float] = None


class LangfuseObservability:
    """
    Singleton comprehensive observability service using Langfuse

    Provides end-to-end tracing, LLM evaluation, and performance monitoring
    across the entire application stack.
    """

    _instance = None
    _initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not self._initialized:
            self._setup_client()
            self._setup_evaluation_tools()
            self._initialized = True

    def _setup_client(self):
        """Initialize Langfuse client with environment variables"""
        try:
            ttl_days = int(os.getenv("LANGFUSE_TTL_DAYS", "90"))

            self.client = Langfuse(
                secret_key=os.getenv("LANGFUSE_SECRET_KEY"),
                public_key=os.getenv("LANGFUSE_PUBLIC_KEY"),
                host=os.getenv("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com"),
                httpx_client=httpx.Client(verify=False),
            )
            logger.info(f"Langfuse client initialized with {ttl_days}-day retention")
        except Exception as e:
            logger.error(f"Failed to initialize Langfuse client: {e}")
            self.client = None

    def _setup_evaluation_tools(self):
        """Setup NLTK and ROUGE for evaluation"""
        try:
            nltk.download('punkt', quiet=True)
            self.rouge_scorer = rouge_scorer.RougeScorer(['rouge1', 'rouge2', 'rougeL'], use_stemmer=True)
            logger.info("Evaluation tools initialized")
        except Exception as e:
            logger.warning(f"Failed to setup evaluation tools: {e}")
            self.rouge_scorer = None

    def reinitialize_client(self):
        """
        Re-initialize Langfuse client (critical for Celery workers after fork)
        
        This must be called in the worker_process_init signal handler to ensure
        the background batch sender thread is running in the worker process.
        """
        logger.info("Re-initializing Langfuse client for forked process...")
        # Force re-initialization without flushing old client (safety for forked process)
        self._setup_client()


    # ============================================================================
    # TRACE ID MANAGEMENT
    # ============================================================================

    def generate_trace_id(self) -> str:
        """Generate a new unique trace ID"""
        return str(uuid.uuid4())

    def get_current_trace_id(self) -> Optional[str]:
        """Get current trace ID from context"""
        return trace_id_context.get()

    def set_trace_id(self, trace_id: str) -> None:
        """Set trace ID in context"""
        trace_id_context.set(trace_id)

    # ============================================================================
    # SESSION CONTEXT MANAGEMENT
    # ============================================================================

    @asynccontextmanager
    async def trace_context(self, trace_id: Optional[str] = None):
        """
        Context manager for trace/session context propagation

        Usage:
            async with observability.trace_context():
                # All operations in this context will be traced
        """
        trace_id = trace_id or self.generate_trace_id()
        token = trace_id_context.set(trace_id)
        logger.info(f"Trace context set: {trace_id}")

        try:
            yield trace_id
        finally:
            trace_id_context.reset(token)
            logger.info(f"Trace context cleared: {trace_id}")

    # ============================================================================
    # FASTAPI MIDDLEWARE
    # ============================================================================

    class TracingMiddleware(BaseHTTPMiddleware):
        """FastAPI middleware for automatic request tracing"""

        def __init__(self, app, observability_service):
            super().__init__(app)
            self.observability = observability_service

        # Paths that should not be traced (health checks, readiness probes)
        SKIP_PATHS = {"/", "/health", "/healthz", "/readyz"}

        async def dispatch(self, request: Request, call_next) -> Response:
            if not self.observability.client:
                return await call_next(request)

            if request.url.path in self.SKIP_PATHS:
                return await call_next(request)

            # Generate session ID for this request
            session_id = request.headers.get("X-Session-ID") or self.observability.generate_session_id()
            start_time = time.time()

            # Set session context
            session_token = session_id_context.set(session_id)

            try:
                # Capture request input data
                request_input = {
                    "method": request.method,
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "query_params": dict(request.query_params),
                }

                # Capture request body for relevant methods
                if request.method in ["POST", "PUT", "PATCH"]:
                    try:
                        body_bytes = await request.body()
                        if body_bytes:
                            body_str = body_bytes.decode('utf-8', errors='ignore')
                            request_input["body"] = body_str[:2000] + "..." if len(body_str) > 2000 else body_str
                    except Exception:
                        request_input["body"] = "<binary or unreadable content>"

                # ── KEY FIX ───────────────────────────────────────────────────
                # In Langfuse SDK v2, sessions MUST be initialized via client.trace(session_id=...).
                # client.span() does not accept session_id and will silently ignore it.
                # ──────────────────────────────────────────────────────────────
                trace_obj = self.observability.client.trace(
                    name=f"HTTP {request.method} {request.url.path}",
                    session_id=session_id,
                    input=request_input,
                    metadata={
                        "session_id": session_id,
                        "type": "http_request",
                        "content_type": request.headers.get("content-type", ""),
                    }
                )

                # Set trace ID and trace object context
                trace_id = trace_obj.id
                trace_token = trace_id_context.set(trace_id)
                trace_obj_token = current_trace_context.set(trace_obj)

                # Process request
                response = await call_next(request)

                # Capture response output data
                response_output = {
                    "status_code": response.status_code,
                    "headers": dict(response.headers),
                }

                # Try to capture response body
                if hasattr(response, 'body') and response.body:
                    try:
                        body_str = response.body.decode('utf-8', errors='ignore')
                        response_output["body"] = body_str[:2000] + "..." if len(body_str) > 2000 else body_str
                    except Exception:
                        response_output["body"] = "<binary or unreadable content>"

                # Update trace with response info and output data
                duration_ms = int((time.time() - start_time) * 1000)
                trace_obj.update(
                    output=response_output,
                    metadata={
                        "duration_ms": duration_ms,
                        "response_size": len(response_output.get("body", "")),
                    }
                )

                logger.info(f"HTTP {request.method} {request.url.path} -> {response.status_code} ({duration_ms}ms) [trace_id={trace_id}]")
                return response

            except Exception as e:
                # Log errors
                duration_ms = int((time.time() - start_time) * 1000)
                if 'trace_obj' in locals():
                    trace_obj.update(
                        metadata={
                            "error": str(e),
                            "duration_ms": duration_ms,
                            "error_type": type(e).__name__,
                        }
                    )
                raise
            finally:
                if 'trace_token' in locals():
                    trace_id_context.reset(trace_token)
                if 'trace_obj_token' in locals():
                    current_trace_context.reset(trace_obj_token)
                session_id_context.reset(session_token)

    # ============================================================================
    # FASTAPI ENDPOINT DECORATORS
    # ============================================================================

    def trace_endpoint(self, operation_name: Optional[str] = None):
        """
        Decorator for tracing FastAPI endpoints.
        Creates a child span under the current HTTP trace.
        """
        def decorator(func: Callable):
            @functools.wraps(func)
            async def wrapper(*args, **kwargs):
                if not self.client:
                    return await func(*args, **kwargs)

                endpoint_name = operation_name or func.__name__
                session_id = self.get_session_context()

                # Get the active trace object from context
                parent_trace = current_trace_context.get()

                if parent_trace:
                    # Create a child span under the active trace
                    span = parent_trace.span(
                        name=endpoint_name,
                        metadata={
                            "session_id": session_id,
                            "operation": endpoint_name,
                            "type": "endpoint",
                        }
                    )
                else:
                    # No active trace (e.g., background thread or manual call)
                    # Create a root trace to ensure session_id is captured
                    span = self.client.trace(
                        name=endpoint_name,
                        session_id=session_id,
                        metadata={
                            "session_id": session_id,
                            "operation": endpoint_name,
                            "type": "endpoint",
                        }
                    )

                try:
                    result = await func(*args, **kwargs)
                    span.update(metadata={"success": True})
                    return result
                except Exception as e:
                    span.update(metadata={"success": False, "error": str(e)})
                    raise
                finally:
                    # trace.end() is not needed in SDK v2 (it flushes on garbage collection or flush())
                    # but span.end() is required for spans.
                    if hasattr(span, 'end'):
                        span.end()

            return wrapper
        return decorator

    # ============================================================================
    # CELERY TASK TRACING
    # ============================================================================

    def trace_celery_task(self, task_name: Optional[str] = None):
        """
        Decorator for tracing Celery tasks.

        Each Celery task runs in a separate worker process with no shared memory,
        so we create a NEW trace — but with the SAME session_id that was stored
        in FileInfo.session_id. All traces sharing a session_id are grouped
        together in the Langfuse Sessions view.
        """
        def decorator(func: Callable):
            # Pre-compute whether this task's signature accepts session_id.
            try:
                _task_sig = inspect.signature(func)
                _task_accepts_session_id = 'session_id' in _task_sig.parameters
            except (ValueError, TypeError):
                _task_accepts_session_id = False

            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                # Always pop session_id so tasks without it in their signature
                # never get an "unexpected keyword argument" error.
                kwarg_session_id = kwargs.pop('session_id', None)
                if _task_accepts_session_id and kwarg_session_id is not None:
                    kwargs['session_id'] = kwarg_session_id

                if not self.client:
                    # Still set the session context even without Langfuse
                    if kwarg_session_id:
                        observability.set_session_context(kwarg_session_id)
                    return func(*args, **kwargs)

                task_name_actual = task_name or f"{func.__module__}.{func.__name__}"
                trace_id = observability.get_current_trace_id()
                session_id = observability.get_session_context()

                # If context is empty, use what was passed as the task kwarg.
                if not session_id and kwarg_session_id:
                    session_id = kwarg_session_id
                    observability.set_session_context(session_id)

                # Enhanced input capture based on task type
                task_input = self._extract_celery_task_input(func.__name__, args, kwargs)

                # ── KEY CHANGE ──────────────────────────────────────────────────
                # Create a TRACE (not a span) so that session_id is honoured and
                # this Celery task appears under the correct session in Langfuse.
                # ────────────────────────────────────────────────────────────────
                lf_trace = self.client.trace(
                    name=f"Celery: {task_name_actual}",
                    input=task_input,
                    session_id=session_id,
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id,
                        "task_name": task_name_actual,
                        "type": "celery_task",
                        "function": func.__name__,
                        "module": func.__module__,
                        "queue": getattr(func, 'queue', {}).get('name', 'default') if hasattr(func, 'queue') else 'default',
                    }
                )

                # Store trace for child spans (agent steps etc.)
                trace_obj_token = current_trace_context.set(lf_trace)

                start_time = time.time()
                try:
                    result = func(*args, **kwargs)
                    duration_ms = int((time.time() - start_time) * 1000)

                    # Enhanced output capture based on task type and result
                    task_output = self._extract_celery_task_output(func.__name__, result, duration_ms)

                    lf_trace.update(
                        output=task_output,
                        metadata={
                            "success": True,
                            "duration_ms": duration_ms,
                            "task_completed": True,
                        }
                    )

                    # Record task success metrics
                    if trace_id:
                        self.client.score(trace_id=trace_id, name=f"{func.__name__}_success", value=1.0)
                        self.client.score(trace_id=trace_id, name=f"{func.__name__}_duration", value=duration_ms)

                    return result

                except Exception as e:
                    duration_ms = int((time.time() - start_time) * 1000)

                    task_output = {
                        "error": str(e),
                        "error_type": type(e).__name__,
                        "success": False,
                        "duration_ms": duration_ms,
                        "task_failed": True,
                        "failure_stage": "execution",
                    }

                    lf_trace.update(
                        output=task_output,
                        metadata={
                            "success": False,
                            "error_type": type(e).__name__,
                            "duration_ms": duration_ms,
                            "task_failed": True,
                        }
                    )

                    # Record task failure metrics
                    if trace_id:
                        self.client.score(trace_id=trace_id, name=f"{func.__name__}_success", value=0.0)
                        self.client.score(trace_id=trace_id, name=f"{func.__name__}_error", value=1.0)

                    raise
                finally:
                    current_trace_context.reset(trace_obj_token)
                    self.client.flush()

            return wrapper
        return decorator

    def _extract_celery_task_input(self, func_name: str, args: tuple, kwargs: dict) -> Dict[str, Any]:
        """Extract meaningful input data based on Celery task type"""
        try:
            # Base input structure
            task_input = {
                "function": func_name,
                "args_count": len(args),
                "kwargs_count": len(kwargs),
            }

            # Task-specific input extraction
            if func_name == "validate_file_task":
                # File validation task
                task_input.update({
                    "task_type": "file_validation",
                    "file_id": args[0] if args else None,
                    "operation": "validate_file",
                    "validation_rules": ["file_exists", "file_size", "file_integrity"]
                })

            elif func_name == "process_document_task":
                # Document processing task
                task_input.update({
                    "task_type": "document_processing",
                    "file_id": args[0] if args else None,
                    "operation": "process_document",
                    "processing_steps": ["ocr", "extraction", "validation"],
                    "expected_output": ["validation_passed", "confidence_score", "merged_result"]
                })

            elif func_name == "generate_highlighted_pdf_task":
                # PDF highlighting task
                task_input.update({
                    "task_type": "pdf_highlighting",
                    "file_id": args[0] if args else None,
                    "operation": "generate_highlights",
                    "steps": ["fetch_ocr", "evidence_agent", "fuzzy_matching", "pdf_generation"]
                })

            else:
                # Generic task input
                task_input.update({
                    "task_type": "generic",
                    "args": args,
                    "kwargs": kwargs,
                })

            return task_input

        except Exception as e:
            logger.warning(f"Failed to extract Celery task input: {e}")
            return {
                "function": func_name,
                "args": args,
                "kwargs": kwargs,
                "extraction_error": str(e)
            }

    def _extract_celery_task_output(self, func_name: str, result, duration_ms: int) -> Dict[str, Any]:
        """Extract meaningful output data based on Celery task type and result"""
        try:
            # Base output structure
            task_output = {
                "success": True,
                "duration_ms": duration_ms,
                "completed_at": datetime.utcnow().isoformat(),
            }

            # Task-specific output extraction
            if func_name == "validate_file_task":
                # File validation result
                task_output.update({
                    "task_type": "file_validation",
                    "validation_result": result,
                    "file_valid": bool(result),
                    "validation_checks": ["exists", "size", "integrity"],
                })

            elif func_name == "process_document_task":
                # Document processing result (WorkflowState dict)
                if isinstance(result, dict):
                    task_output.update({
                        "task_type": "document_processing",
                        "processing_complete": result.get("validation_passed", False),
                        "confidence_score": result.get("confidence_score", 0.0),
                        "pages_processed": result.get("total_pages", 0),
                        "validation_errors": len(result.get("validation_errors", [])),
                        "workflow_state": {
                            "has_ocr_pages": bool(result.get("ocr_pages")),
                            "has_batch_results": bool(result.get("batch_results")),
                            "has_merged_result": bool(result.get("merged_result")),
                            "validation_passed": result.get("validation_passed", False),
                        },
                        "processing_metrics": {
                            "total_pages": result.get("total_pages", 0),
                            "validation_passed": result.get("validation_passed", False),
                            "confidence_score": result.get("confidence_score", 0.0),
                        }
                    })
                else:
                    task_output.update({
                        "task_type": "document_processing",
                        "result_type": type(result).__name__,
                        "result_value": str(result)[:500],
                    })

            elif func_name == "generate_highlighted_pdf_task":
                # PDF highlighting results
                task_output.update({
                    "task_type": "pdf_highlighting",
                    "success": True,
                    "file_id": result if isinstance(result, int) else None,
                    "processing_complete": True
                })

            else:
                # Generic task output
                task_output.update({
                    "task_type": "generic",
                    "result": str(result)[:1000] if result is not None else None,
                    "result_type": type(result).__name__,
                    "has_result": result is not None,
                })

            return task_output

        except Exception as e:
            logger.warning(f"Failed to extract Celery task output: {e}")
            return {
                "success": True,
                "duration_ms": duration_ms,
                "result": str(result)[:1000] if result is not None else None,
                "extraction_error": str(e)
            }

    # ============================================================================
    # LANGGRAPH INTEGRATION
    # ============================================================================

    def get_langgraph_callback(self) -> Optional[Any]:
        """Get LangGraph callback handler for workflow tracing"""
        # Note: CallbackHandler not available in Langfuse 3.x
        # LangGraph integration is handled via manual span creation
        logger.warning("LangGraph callback handler not available in current Langfuse version")
        return None

    def trace_langgraph_workflow(self, workflow_name: str, input_state: Optional[Dict[str, Any]] = None, user_id: Optional[int] = None, session_id: Optional[str] = None):
        """
        Context manager for tracing LangGraph workflows with comprehensive input/output capture

        Usage:
            with observability.trace_langgraph_workflow("document_processing", initial_state, user_id=123, session_id="session_abc") as tracer:
                result = workflow.ainvoke(initial_state)
                tracer.set_output(result)
        """
        @contextmanager
        def _trace_context():
            if not self.client:
                yield lambda output=None: None
                return

            trace_id = self.get_current_trace_id()
            session_id_final = session_id or self.generate_session_id()

            # Capture comprehensive workflow input data with user context
            workflow_input = {
                "workflow_name": workflow_name,
                "agent_sequence": ["ocr_agent", "scan_agent", "mapping_agent", "validation_agent"],
                "user_context": {
                    "user_id": user_id,
                    "session_id": session_id_final,
                    "trace_id": trace_id,
                },
                "input_state": {
                    "file_id": input_state.get("file_id") if input_state else None,
                    "file_path": input_state.get("file_path") if input_state else None,
                    "template_keys": list(input_state.get("template_config", {}).keys()) if input_state and input_state.get("template_config") else [],
                    "field_count": len(input_state.get("field_descriptions", {})) if input_state and input_state.get("field_descriptions") else 0,
                    "state_keys": list(input_state.keys()) if input_state else [],
                    "has_file": bool(input_state.get("file_path")) if input_state else False,
                    "total_pages": input_state.get("total_pages", 0) if input_state else 0,
                } if input_state else None,
                "workflow_metadata": {
                    "type": "agentic_document_processing",
                    "agent_count": 5,
                    "expected_output": ["validation_passed", "confidence_score", "merged_result"]
                }
            }

            lf_trace = current_trace_context.get()
            if lf_trace is not None:
                span = lf_trace.span(
                    name=f"LangGraph: {workflow_name}",
                    input=workflow_input,
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id_final,
                        "user_id": user_id,
                        "workflow_name": workflow_name,
                        "type": "langgraph_workflow",
                        "agentic_flow": True,
                        "input_state_size": len(str(input_state)) if input_state else 0,
                    }
                )
            else:
                span = self.client.trace(
                    name=f"LangGraph: {workflow_name}",
                    session_id=session_id_final,
                    input=workflow_input,
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id_final,
                        "user_id": user_id,
                        "workflow_name": workflow_name,
                        "type": "langgraph_workflow",
                        "agentic_flow": True,
                        "input_state_size": len(str(input_state)) if input_state else 0,
                    }
                )

            start_time = time.time()
            output_data = None
            agent_timings = {}
            agent_start_times = {}

            def set_output(output):
                nonlocal output_data
                output_data = output

            def start_agent(agent_name):
                agent_start_times[agent_name] = time.time()

            def end_agent(agent_name):
                if agent_name in agent_start_times:
                    duration = time.time() - agent_start_times[agent_name]
                    agent_timings[agent_name] = duration

            try:
                # Make agent tracking functions available
                span._start_agent = start_agent
                span._end_agent = end_agent

                yield set_output
                duration_ms = int((time.time() - start_time) * 1000)

                # Capture comprehensive workflow output data
                workflow_output = {
                    "success": True,
                    "duration_ms": duration_ms,
                    "total_workflow_time": duration_ms,
                    "user_context": {
                        "user_id": user_id,
                        "session_id": session_id_final,
                        "trace_id": trace_id,
                    },
                    "output_state": {
                        "validation_passed": output_data.get("validation_passed") if output_data else False,
                        "confidence_score": output_data.get("confidence_score") if output_data else 0.0,
                        "error_count": len(output_data.get("validation_errors", [])) if output_data else 0,
                        "processing_complete": bool(output_data.get("validation_passed")) if output_data else False,
                        "has_error": bool(output_data.get("error")) if output_data else False,
                        "final_result_keys": list(output_data.get("merged_result", {}).keys()) if output_data and output_data.get("merged_result") else [],
                    } if output_data else None,
                    "agent_performance": {
                        "agent_timings": {k: f"{v:.2f}s" for k, v in agent_timings.items()},
                        "total_agents": len(agent_timings),
                        "avg_agent_time": f"{(sum(agent_timings.values()) / len(agent_timings)):.2f}s" if agent_timings else "0.00s"
                    },
                    "processing_metrics": {
                        "pages_processed": output_data.get("total_pages") if output_data else 0,
                        "ocr_quality_avg": output_data.get("ocr_confidence_avg") if output_data else 0.0,
                        "extraction_rate": output_data.get("extraction_rate") if output_data else 0.0
                    }
                }

                span.update(
                    output=workflow_output,
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id_final,
                        "user_id": user_id,
                        "success": True,
                        "duration_ms": duration_ms,
                        "validation_passed": output_data.get("validation_passed") if output_data else False,
                        "confidence_score": output_data.get("confidence_score") if output_data else 0.0,
                        "output_state_size": len(str(output_data)) if output_data else 0,
                        "agents_executed": len(agent_timings),
                        "workflow_complete": True,
                    }
                )

                # Record workflow success metrics
                if trace_id:
                    self.client.score(trace_id=trace_id, name="workflow_success", value=1.0)
                    self.client.score(trace_id=trace_id, name="workflow_duration_ms", value=duration_ms)
                    if output_data and output_data.get("confidence_score"):
                        self.client.score(trace_id=trace_id, name="workflow_confidence", value=output_data["confidence_score"])

            except Exception as e:
                duration_ms = int((time.time() - start_time) * 1000)

                workflow_output = {
                    "error": str(e),
                    "error_type": type(e).__name__,
                    "success": False,
                    "duration_ms": duration_ms,
                    "user_context": {
                        "user_id": user_id,
                        "session_id": session_id_final,
                        "trace_id": trace_id,
                    },
                    "failed_at_agent": len(agent_timings),  # Which agent failed
                    "partial_results": bool(output_data),  # Any partial output?
                }

                span.update(
                    output=workflow_output,
                    metadata={
                        "trace_id": trace_id,
                        "session_id": session_id_final,
                        "user_id": user_id,
                        "success": False,
                        "error_type": type(e).__name__,
                        "duration_ms": duration_ms,
                        "workflow_failed": True,
                        "agents_completed": len(agent_timings),
                    }
                )

                # Record workflow failure metrics
                if trace_id:
                    self.client.score(trace_id=trace_id, name="workflow_success", value=0.0)
                    self.client.score(trace_id=trace_id, name="workflow_error", value=1.0)

                raise
            finally:
                if hasattr(span, 'end'):
                    span.end()

        return _trace_context()

    # ============================================================================
    # LLM CALL TRACING WITH EVALUATION
    # ============================================================================

    def trace_llm_call_with_evaluation(
        self,
        component: str,
        input_text: str,
        output_text: str,
        model: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Optional[Any]:
        """Start tracing an LLM call with evaluation setup"""
        if not self.client:
            return None

        trace_id = self.get_current_trace_id()

        try:
            lf_trace = current_trace_context.get()
            session_id = self.get_session_context()
            gen_kwargs = dict(
                name=f"{component}_llm_call",
                model=model,
                input=input_text,
                output=output_text,
                metadata={
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "component": component,
                    "type": "llm_call",
                    "model": model,
                    **(metadata or {})
                }
            )

            if lf_trace is not None:
                generation = lf_trace.generation(**gen_kwargs)
            else:
                # Setup a standalone trace to hold this generation
                standalone_trace = self.client.trace(name=f"{component}_standalone", session_id=session_id)
                generation = standalone_trace.generation(**gen_kwargs)
            
            return generation
        except Exception as e:
            logger.error(f"Failed to start LLM tracing: {e}")
            return None

    def update_llm_call_scores(
        self,
        span: Any,
        component: str,
        input_text: str,
        output_text: str,
        reference_output: Optional[str] = None
    ) -> None:
        """Update LLM call with final output and evaluation scores"""
        if not span or not self.client:
            return

        try:
            metrics = self._calculate_llm_metrics(input_text, output_text, reference_output)
            trace_id = self.get_current_trace_id()

            span.update(
                output=output_text,
                metadata={
                    "trace_id": trace_id,
                    "component": component,
                    **vars(metrics)
                }
            )
        except Exception as e:
            logger.error(f"Failed to update LLM scores: {e}")

    def _calculate_llm_metrics(
        self,
        input_text: str,
        output_text: str,
        reference_output: Optional[str] = None
    ) -> LLMCallMetrics:
        """Calculate comprehensive metrics for LLM call"""
        input_length = len(input_text)
        output_length = len(output_text)
        token_count = self._estimate_token_count(input_text + output_text)
        success_score = 1.0 if output_text and len(output_text.strip()) > 0 else 0.0

        bleu_score = rouge1_score = rouge2_score = rougeL_score = None

        if reference_output and self.rouge_scorer:
            try:
                reference_tokens = nltk.word_tokenize(reference_output.lower())
                candidate_tokens = nltk.word_tokenize(output_text.lower())
                smoothing = SmoothingFunction().method1
                bleu_score = sentence_bleu([reference_tokens], candidate_tokens, smoothing_function=smoothing)

                rouge_scores = self.rouge_scorer.score(reference_output, output_text)
                rouge1_score = rouge_scores['rouge1'].fmeasure
                rouge2_score = rouge_scores['rouge2'].fmeasure
                rougeL_score = rouge_scores['rougeL'].fmeasure
            except Exception as e:
                logger.warning(f"Failed to calculate evaluation scores: {e}")

        return LLMCallMetrics(
            input_length=input_length,
            output_length=output_length,
            token_count=token_count,
            processing_time_ms=0,
            success_score=success_score,
            bleu_score=bleu_score,
            rouge1_score=rouge1_score,
            rouge2_score=rouge2_score,
            rougeL_score=rougeL_score,
        )

    def _estimate_token_count(self, text: str) -> int:
        """Rough token estimation (approx 4 chars per token)"""
        return len(text) // 4

    # ============================================================================
    # ENHANCED INPUT/OUTPUT EXTRACTION (FROM REFERENCE)
    # ============================================================================

    def _extract_input_data(self, func, args, kwargs) -> Dict[str, Any]:
        """Extract meaningful input data for tracing (enhanced from reference)"""
        try:
            input_data = {
                "function_name": func.__name__,
                "args_count": len(args),
                "kwargs_count": len(kwargs),
            }

            # Add args if they are simple types
            if len(args) > 0:
                simple_args = []
                for arg in args:
                    if isinstance(arg, (str, int, float, bool, type(None))):
                        simple_args.append(arg)
                    elif isinstance(arg, dict):
                        # If it's a workflow state or similar, include key fields but avoid huge blobs
                        # For Phase 1, we want to see what's being passed between agents
                        simple_dict = {}
                        for k, v in arg.items():
                            if k in ["file_path", "file_id", "current_batch_index", "total_batches", "validation_passed"]:
                                simple_dict[k] = v
                            elif isinstance(v, (str, int, float, bool, type(None))):
                                if isinstance(v, str) and len(v) > 1000:
                                    simple_dict[k] = v[:1000] + "..."
                                else:
                                    simple_dict[k] = v
                        simple_args.append(simple_dict if simple_dict else f"dict({len(arg)} keys)")
                    elif isinstance(arg, (list, tuple)):
                        simple_args.append(f"{type(arg).__name__}({len(arg)} items)")
                    else:
                        simple_args.append(str(type(arg).__name__))
                input_data["args"] = simple_args

            # Add kwargs if they are simple types
            if kwargs:
                simple_kwargs = {}
                for key, value in kwargs.items():
                    if isinstance(value, (str, int, float, bool, type(None))):
                        if isinstance(value, str) and len(value) > 2000:
                            simple_kwargs[key] = value[:2000] + "..."
                        else:
                            simple_kwargs[key] = value
                    elif isinstance(value, dict):
                        # For prompt templates and configurations
                        if len(str(value)) < 2000:
                            simple_kwargs[key] = value
                        else:
                            simple_kwargs[key] = f"dict({len(value)} keys)"
                    elif isinstance(value, (list, tuple)):
                        simple_kwargs[key] = f"{type(value).__name__}({len(value)} items)"
                    else:
                        simple_kwargs[key] = str(type(value).__name__)
                input_data["kwargs"] = simple_kwargs

            return input_data
        except Exception as e:
            logger.warning(f"Failed to extract input data: {e}")
            return {"error": "Failed to extract input data"}

    def _extract_output_data(self, result) -> Dict[str, Any]:
        """Extract meaningful output data for tracing (enhanced from reference)"""
        try:
            if isinstance(result, (str, int, float, bool, type(None))):
                return {"result": result, "type": type(result).__name__}
            elif isinstance(result, (list, tuple)):
                # If it's a list of OCR results or similar, provide more detail
                return {
                    "result_type": type(result).__name__,
                    "length": len(result),
                    "sample": str(result)[:2000] if result else None
                }
            elif isinstance(result, dict):
                # Extract actual merged result or validation output if present
                output = {
                    "result_type": "dict",
                    "keys_count": len(result),
                }
                
                # Capture key fields that users want to see
                for k in ["validation_passed", "confidence_score", "merged_result", "extraction_rate", "error"]:
                    if k in result:
                        output[k] = result[k]
                
                # Also include a larger sample
                output["sample"] = str(result)[:3000] if result else None
                return output
            else:
                return {"result_type": type(result).__name__, "repr": str(result)[:1000]}
        except Exception as e:
            logger.warning(f"Failed to extract output data: {e}")
            return {"error": "Failed to extract output data"}

    # ============================================================================
    # SESSION CONTEXT MANAGEMENT (FROM REFERENCE)
    # ============================================================================

    def generate_session_id(self) -> str:
        """Generate a unique session ID for tracing"""
        return str(uuid.uuid4())

    def get_session_context(self) -> Optional[str]:
        """Get the current session ID from context"""
        return session_id_context.get()

    def set_session_context(self, session_id: str):
        """Set the session ID in the current context for automatic propagation"""
        session_id_context.set(session_id)

    @contextmanager
    def session_context(self, session_id: str):
        """Context manager to set session ID for all traces within the context"""
        token = session_id_context.set(session_id)
        try:
            yield
        finally:
            session_id_context.reset(token)

    # ============================================================================
    # COMPREHENSIVE LLM EVALUATION (FROM REFERENCE)
    # ============================================================================

    def calculate_bleu_score(self, reference: str, candidate: str) -> float:
        """Calculate BLEU score between reference and candidate text"""
        try:
            reference_tokens = nltk.word_tokenize(reference.lower())
            candidate_tokens = nltk.word_tokenize(candidate.lower())

            smoothing = SmoothingFunction().method1
            bleu_score = sentence_bleu([reference_tokens], candidate_tokens, smoothing_function=smoothing)
            return float(bleu_score)
        except Exception as e:
            logger.error(f"Error calculating BLEU score: {e}")
            return 0.0

    def calculate_rouge_scores(self, reference: str, candidate: str) -> Dict[str, float]:
        """Calculate ROUGE scores between reference and candidate text"""
        try:
            scorer = self.rouge_scorer
            if not scorer:
                return {"error": "ROUGE scorer not available"}

            scores = scorer.score(reference, candidate)
            return {
                'rouge1_fmeasure': float(scores['rouge1'].fmeasure),
                'rouge1_precision': float(scores['rouge1'].precision),
                'rouge1_recall': float(scores['rouge1'].recall),
                'rouge2_fmeasure': float(scores['rouge2'].fmeasure),
                'rouge2_precision': float(scores['rouge2'].precision),
                'rouge2_recall': float(scores['rouge2'].recall),
                'rougeL_fmeasure': float(scores['rougeL'].fmeasure),
                'rougeL_precision': float(scores['rougeL'].precision),
                'rougeL_recall': float(scores['rougeL'].recall)
            }
        except Exception as e:
            logger.error(f"Error calculating ROUGE scores: {e}")
            return {
                'rouge1_fmeasure': 0.0,
                'rouge1_precision': 0.0,
                'rouge1_recall': 0.0,
                'rouge2_fmeasure': 0.0,
                'rouge2_precision': 0.0,
                'rouge2_recall': 0.0,
                'rougeL_fmeasure': 0.0,
                'rougeL_precision': 0.0,
                'rougeL_recall': 0.0
            }

    def record_llm_evaluation_scores(self, trace_id: str, reference_text: str, generated_text: str,
                                   component: str, session_id: Optional[str] = None):
        """Record BLEU and ROUGE scores for LLM evaluation"""
        if not self.client:
            logger.warning("Langfuse client not available, skipping LLM evaluation scoring")
            return

        try:
            bleu_score = self.calculate_bleu_score(reference_text, generated_text)
            rouge_scores = self.calculate_rouge_scores(reference_text, generated_text)

            lf_trace = current_trace_context.get()
            span_kwargs = dict(
                name=f"{component}_evaluation",
                metadata={
                    "session_id": session_id,
                    "component": component,
                    "reference_text": reference_text[:500],
                    "generated_text": generated_text[:500],
                    "bleu_score": bleu_score,
                    **rouge_scores
                }
            )
            
            if lf_trace is not None:
                span = lf_trace.span(**span_kwargs)
            else:
                span_kwargs["session_id"] = session_id
                span = self.client.trace(**span_kwargs)

            # Create individual scores
            self.client.score(trace_id=trace_id, name=f"{component}_bleu", value=bleu_score)
            for metric, score in rouge_scores.items():
                if "fmeasure" in metric:  # Only record F-measure scores
                    self.client.score(trace_id=trace_id, name=f"{component}_{metric}", value=score)

            if hasattr(span, 'end'):
                span.end()
            logger.info(f"Recorded LLM evaluation scores for {component}: BLEU={bleu_score:.4f}")

        except Exception as e:
            logger.error(f"Failed to record LLM evaluation scores: {e}")

    def record_llm_call_scores(self, trace_id: str, component: str, input_text: str, output_text: str,
                             reference_text: Optional[str] = None, session_id: Optional[str] = None):
        """Record comprehensive scores for LLM calls"""
        if not self.client:
            logger.warning("Langfuse client not available, skipping LLM call scoring")
            return

        try:
            input_length = len(input_text) if input_text else 0
            output_length = len(output_text) if output_text else 0
            input_tokens = input_length // 4
            output_tokens = output_length // 4
            success_score = 1.0 if output_text and output_text.strip() else 0.0

            operational_scores = {
                f"{component}_input_length": input_length,
                f"{component}_output_length": output_length,
                f"{component}_input_tokens": input_tokens,
                f"{component}_output_tokens": output_tokens,
                f"{component}_success": success_score,
            }

            for score_name, value in operational_scores.items():
                self.client.score(trace_id=trace_id, name=score_name, value=value)

            if reference_text and output_text:
                self.record_llm_evaluation_scores(trace_id, reference_text, output_text, component, session_id)

            logger.info(f"Recorded LLM call scores for {component}: input_len={input_length}, success={success_score}")

        except Exception as e:
            logger.error(f"Failed to record LLM call scores: {e}")

    # ============================================================================
    # ENHANCED ERROR HANDLING (FROM REFERENCE)
    # ============================================================================

    def record_error(self, component: str, error_type: str, error_message: str = "", session_id: Optional[str] = None):
        """Record an error in the trace with full context"""
        if not self.client:
            return

        try:
            lf_trace = current_trace_context.get()
            span_kwargs = dict(
                name=f"error_{component}",
                metadata={
                    "session_id": session_id,
                    "component": component,
                    "error_type": error_type,
                    "error_message": error_message,
                    "timestamp": datetime.utcnow().isoformat()
                }
            )

            if lf_trace is not None:
                span = lf_trace.span(**span_kwargs)
            else:
                span_kwargs["session_id"] = session_id
                span = self.client.trace(**span_kwargs)

            span.update(
                tags=["error"],
                input={
                    "component": component,
                    "error_type": error_type,
                },
                output={
                    "message": error_message,
                }
            )
            if hasattr(span, 'end'):
                span.end()
            logger.info(f"Recorded error: {component} - {error_type}")
        except Exception as e:
            logger.error(f"Failed to record error: {e}")

    def record_api_request(self, method: str, path: str, status_code: int, process_time: float, session_id: Optional[str] = None):
        """Record an API request for observability"""
        if not self.client:
            logger.warning("Langfuse client not available, skipping API request recording")
            return

        try:
            lf_trace = current_trace_context.get()
            span_kwargs = dict(
                name=f"api_request_{method}_{path}",
                metadata={
                    "session_id": session_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "process_time": process_time,
                }
            )

            if lf_trace is not None:
                span = lf_trace.span(**span_kwargs)
            else:
                span_kwargs["session_id"] = session_id
                span = self.client.trace(**span_kwargs)

            # Treat method/path as input and status/time as output so they appear in Langfuse columns
            span.update(
                tags=["api_request"],
                input={
                    "method": method,
                    "path": path,
                },
                output={
                    "status_code": status_code,
                    "process_time": process_time,
                }
            )
            if hasattr(span, 'end'):
                span.end()
            logger.info(f"Recorded API request: {method} {path} - {status_code} in {process_time:.3f}s")
        except Exception as e:
            logger.error(f"Failed to record API request: {e}")

    # ============================================================================
    # TRACE URL GENERATION
    # ============================================================================

    def get_trace_url(self, trace_id: str) -> Optional[str]:
        """Get the URL to view the trace in Langfuse dashboard"""
        if not self.client or not os.getenv("LANGFUSE_BASE_URL"):
            return None

        base_url = os.getenv("LANGFUSE_BASE_URL", "").rstrip('/')
        return f"{base_url}/trace/{trace_id}"

    # ============================================================================
    # TRACE FLUSHING & HEALTH CHECKS
    # ============================================================================

    def flush(self):
        """Flush all pending traces to Langfuse"""
        if self.client:
            try:
                self.client.flush()
                logger.info("Flushed Langfuse traces")
            except Exception as e:
                logger.error(f"Failed to flush Langfuse traces: {e}")

    def get_registry_stats(self):
        """Get registry stats (placeholder for compatibility)"""
        return "Langfuse tracing enabled"

    def record_operation_success(self, operation_name: str, session_id: Optional[str] = None):
        """Record a successful operation"""
        if not self.client:
            return

        try:
            lf_trace = current_trace_context.get()
            span_kwargs = dict(
                name=f"{operation_name}_success",
                metadata={
                    "session_id": session_id,
                    "operation_name": operation_name,
                    "tags": ["success"]
                }
            )
            
            if lf_trace is not None:
                span = lf_trace.span(**span_kwargs)
            else:
                span_kwargs["session_id"] = session_id
                span = self.client.trace(**span_kwargs)
            if hasattr(span, 'end'):
                span.end()
            logger.info(f"Recorded operation success: {operation_name}")
        except Exception as e:
            logger.error(f"Failed to record operation success: {e}")

    # ============================================================================
    # ENHANCED TRACE FUNCTION DECORATOR
    # ============================================================================

    def trace_function(self, func_name: Optional[str] = None, session_id: Optional[str] = None,
                      tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None):
        """Enhanced decorator to trace any function's input and output"""
        def decorator(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                if not self.client:
                    return func(*args, **kwargs)

                span_name = func_name or f"{func.__name__}"
                trace_session_id = session_id or self.get_session_context() or self.generate_session_id()
                trace_tags = tags or ["function_call"]

                try:
                    lf_trace = current_trace_context.get()
                    span_kwargs = dict(
                        name=span_name,
                        metadata={
                            "session_id": trace_session_id,
                            "tags": trace_tags,
                            **(metadata or {})
                        }
                    )
                    
                    if lf_trace is not None:
                        span = lf_trace.span(**span_kwargs)
                    else:
                        span_kwargs["session_id"] = trace_session_id
                        span = self.client.trace(**span_kwargs)
                    
                    input_data = self._extract_input_data(func, args, kwargs)
                    span.update(
                        input=input_data
                    )

                    result = func(*args, **kwargs)
                    output_data = self._extract_output_data(result)

                    span.update(output=output_data)
                    if hasattr(span, 'end'):
                        span.end()
                    logger.info(f"Traced function: {func.__name__} with session {trace_session_id}")
                    return result

                except Exception as e:
                    logger.error(f"Error in traced function {func.__name__}: {e}")
                    return func(*args, **kwargs)

            return wrapper
        return decorator

    # ============================================================================
    # AGENT STEP TRACING (FOR AGENT / LANGGRAPH FLOWS)
    # ============================================================================

    def trace_agent_step(
        self,
        agent_name: Optional[str] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """
        Decorator to trace individual agent steps (works for sync & async functions).

        Usage in an agent node:
            @observability.trace_agent_step("query_generator")
            async def run(self, state: dict) -> dict:
                ...
        """

        def decorator(func: Callable):
            is_async = inspect.iscoroutinefunction(func)

            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                if not self.client:
                    return await func(*args, **kwargs)

                span_name = agent_name or func.__name__
                session_id = self.get_session_context()
                trace_tags = tags or ["agent_step"]

                lf_trace = current_trace_context.get()
                if lf_trace is not None:
                    span = lf_trace.span(
                        name=span_name,
                        metadata={
                            "session_id": session_id,
                            "tags": trace_tags,
                            **(metadata or {})
                        }
                    )
                else:
                    span = self.client.trace(
                        name=span_name,
                        session_id=session_id,
                        metadata={
                            "session_id": session_id,
                            "tags": trace_tags,
                            **(metadata or {})
                        }
                    )

                start_time = time.time()
                
                # Set as current parent for nested calls
                parent_token = parent_span_id_context.set(span.id)
                
                try:
                    input_data = self._extract_input_data(func, args, kwargs)
                    span.update(
                        input=input_data
                    )

                    result = await func(*args, **kwargs)
                    duration_ms = int((time.time() - start_time) * 1000)
                    output_data = self._extract_output_data(result)
                    span.update(
                        output=output_data,
                        metadata={**(metadata or {}), "duration_ms": duration_ms, "success": True}
                    )
                    return result
                except Exception as e:  # pragma: no cover - defensive
                    duration_ms = int((time.time() - start_time) * 1000)
                    span.update(
                        output={"error": str(e), "duration_ms": duration_ms},
                        metadata={**(metadata or {}), "duration_ms": duration_ms, "success": False}
                    )
                    raise
                finally:
                    parent_span_id_context.reset(parent_token)
                    if hasattr(span, 'end'):
                        span.end()

            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                if not self.client:
                    return func(*args, **kwargs)

                span_name = agent_name or func.__name__
                session_id = self.get_session_context()
                trace_tags = tags or ["agent_step"]

                lf_trace = current_trace_context.get()
                if lf_trace is not None:
                    span = lf_trace.span(
                        name=span_name,
                        metadata={
                            "session_id": session_id,
                            "tags": trace_tags,
                            **(metadata or {})
                        }
                    )
                else:
                    span = self.client.trace(
                        name=span_name,
                        session_id=session_id,
                        metadata={
                            "session_id": session_id,
                            "tags": trace_tags,
                            **(metadata or {})
                        }
                    )

                start_time = time.time()
                
                # Set as current parent for nested calls
                parent_token = parent_span_id_context.set(span.id)
                
                try:
                    input_data = self._extract_input_data(func, args, kwargs)
                    span.update(
                        input=input_data
                    )

                    result = func(*args, **kwargs)
                    duration_ms = int((time.time() - start_time) * 1000)
                    output_data = self._extract_output_data(result)
                    span.update(
                        output=output_data,
                        metadata={**(metadata or {}), "duration_ms": duration_ms, "success": True}
                    )
                    return result
                except Exception as e:  # pragma: no cover - defensive
                    duration_ms = int((time.time() - start_time) * 1000)
                    span.update(
                        output={"error": str(e), "duration_ms": duration_ms},
                        metadata={**(metadata or {}), "duration_ms": duration_ms, "success": False}
                    )
                    raise
                finally:
                    parent_span_id_context.reset(parent_token)
                    if hasattr(span, 'end'):
                        span.end()

            return async_wrapper if is_async else sync_wrapper

        return decorator

    # ============================================================================
    # OPERATION TRACING CONTEXT MANAGER
    # ============================================================================

    @contextmanager
    def trace_operation(self, operation_name: str, session_id: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None):
        """Context manager to trace operations with enhanced error handling"""
        if not self.client:
            yield None
            return

        span = None
        try:
            lf_trace = current_trace_context.get()
            span_kwargs = dict(
                name=operation_name,
                metadata={
                    "session_id": session_id or self.get_session_context(),
                    **(metadata or {})
                }
            )
            
            if lf_trace is not None:
                span = lf_trace.span(**span_kwargs)
            else:
                span_kwargs["session_id"] = session_id or self.get_session_context()
                span = self.client.trace(**span_kwargs)

            yield span

        except Exception as e:
            logger.error(f"Error in trace_operation {operation_name}: {e}")
            if span:
                try:
                    span.update(
                        tags=["error"],
                        metadata={
                            "error_message": str(e),
                            "operation_name": operation_name
                        }
                    )
                except Exception as span_error:
                    logger.error(f"Failed to record error in span: {span_error}")
            yield None
        finally:
            if span:
                try:
                    if hasattr(span, 'end'):
                        span.end()
                except Exception as end_error:
                    logger.error(f"Error ending span: {end_error}")

    # ============================================================================
    # PERFORMANCE MONITORING
    # ============================================================================

    @asynccontextmanager
    async def performance_monitor(self, component_name: str, metadata: Optional[Dict[str, Any]] = None):
        """
        Async context manager for performance monitoring

        Usage:
            async with observability.performance_monitor("database_query"):
                result = await db.execute(query)
        """
        if not self.client:
            async with asynccontextmanager(lambda: (yield))():
                yield
            return

        trace_id = self.get_current_trace_id()
        start_time = time.time()

        lf_trace = current_trace_context.get()
        span_kwargs = dict(
            name=f"Performance: {component_name}",
            metadata={
                "trace_id": trace_id,
                "component": component_name,
                "type": "performance",
                **(metadata or {})
            }
        )
        
        if lf_trace is not None:
            span = lf_trace.span(**span_kwargs)
        else:
            span = self.client.trace(**span_kwargs)

        try:
            yield
        finally:
            duration_ms = int((time.time() - start_time) * 1000)
            span.update(metadata={"duration_ms": duration_ms})
            if hasattr(span, 'end'):
                span.end()
            logger.info(f"⏱️ {component_name} completed in {duration_ms}ms")

    # ============================================================================
    # AUDIT LOG CORRELATION
    # ============================================================================

    def create_audit_log(
        self,
        user_id: int,
        action: str,
        table_name: str,
        record_id: Optional[int] = None,
        old_values: Optional[Dict] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> None:
        """
        Create audit log with trace correlation

        Usage:
            observability.create_audit_log(
                user_id=1,
                action="CREATE",
                table_name="templates",
                record_id=template.id
            )
        """
        if not self.client:
            return

        trace_id = self.get_current_trace_id()

        try:
            # Put old_values into input so it shows in Langfuse `Input` column
            self.client.event(
                name=f"Audit: {action} {table_name}",
                input={
                    "old_values": old_values,
                    "action": action,
                    "table_name": table_name,
                    "record_id": record_id,
                },
                metadata={
                    "trace_id": trace_id,
                    "user_id": user_id,
                    "action": action,
                    "table_name": table_name,
                    "record_id": record_id,
                    "old_values": old_values,
                    "type": "audit_log",
                    **(metadata or {})
                }
            )
        except Exception as e:
            logger.error(f"Failed to create audit log: {e}")

    # ============================================================================
    # CUSTOM EVENT LOGGING
    # ============================================================================

    def log_event(
        self,
        event_name: str,
        event_data: Dict[str, Any],
        level: str = "info"
    ) -> None:
        """Log custom events with trace correlation"""
        if not self.client:
            return

        trace_id = self.get_current_trace_id()

        try:
            # Send event_data as both input and metadata to surface it clearly in Langfuse
            self.client.event(
                name=event_name,
                input=event_data,
                metadata={
                    "trace_id": trace_id,
                    "level": level,
                    "type": "custom_event",
                    **event_data
                }
            )

            # Also log to standard logger
            log_method = getattr(logger, level, logger.info)
            log_method(f"Event: {event_name} - {event_data}")

        except Exception as e:
            logger.error(f"Failed to log event {event_name}: {e}")




# ============================================================================
# GLOBAL INSTANCE
# ============================================================================

observability = LangfuseObservability()


# ============================================================================
# UTILITY FUNCTIONS FOR EASY INTEGRATION
# ============================================================================

def get_current_trace_id() -> Optional[str]:
    """Get current trace ID"""
    return observability.get_current_trace_id()


def set_trace_id(trace_id: str) -> None:
    """Set trace ID in context"""
    observability.set_trace_id(trace_id)


def generate_session_id() -> str:
    """Convenience function to generate session ID"""
    return observability.generate_session_id()


def get_session_context() -> Optional[str]:
    """Get the current session ID from context"""
    return observability.get_session_context()


def set_session_context(session_id: str):
    """Set the session ID in the current context for automatic propagation"""
    observability.set_session_context(session_id)


@contextmanager
def session_context(session_id: str):
    """Context manager to set session ID for all traces within the context"""
    with observability.session_context(session_id):
        yield


def trace_api_call(func):
    """Convenience decorator for tracing API calls"""
    return observability.trace_api_call(func)


def trace_function(func_name: Optional[str] = None, session_id: Optional[str] = None,
                  tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None):
    """Convenience decorator for tracing any function's input and output"""
    return observability.trace_function(func_name, session_id, tags, metadata)


def record_error(component: str, error_type: str, error_message: str = "", session_id: Optional[str] = None):
    """Convenience function to record errors"""
    observability.record_error(component, error_type, error_message, session_id)


def record_api_request(method: str, path: str, status_code: int, process_time: float, session_id: Optional[str] = None):
    """Convenience function to record API requests"""
    observability.record_api_request(method, path, status_code, process_time, session_id)


def get_trace_url(trace_id: str) -> Optional[str]:
    """Convenience function to get trace URL"""
    return observability.get_trace_url(trace_id)


@asynccontextmanager
async def trace_context(trace_id: Optional[str] = None):
    """Context manager for trace context"""
    async with observability.trace_context(trace_id) as tid:
        yield tid


def trace_endpoint(operation_name: Optional[str] = None):
    """Decorator for endpoint tracing"""
    return observability.trace_endpoint(operation_name)


def trace_celery_task(task_name: Optional[str] = None):
    """Decorator for Celery task tracing"""
    return observability.trace_celery_task(task_name)


@contextmanager
def trace_langgraph_workflow(workflow_name: str, input_state: Optional[Dict[str, Any]] = None, user_id: Optional[int] = None, session_id: Optional[str] = None):
    """Context manager for LangGraph workflow tracing"""
    with observability.trace_langgraph_workflow(workflow_name, input_state, user_id, session_id) as set_output:
        yield set_output


@asynccontextmanager
async def performance_monitor(component_name: str, metadata: Optional[Dict[str, Any]] = None):
    """Context manager for performance monitoring"""
    async with observability.performance_monitor(component_name, metadata):
        yield


# ============================================================================
# FASTAPI INTEGRATION HELPERS
# ============================================================================

def add_langfuse_middleware(app):
    """
    Add Langfuse tracing middleware to FastAPI app

    Usage:
        from app.services.observability import add_langfuse_middleware

        app = FastAPI()
        add_langfuse_middleware(app)
    """
    app.add_middleware(observability.TracingMiddleware, observability_service=observability)


def get_langgraph_callback():
    """Get LangGraph callback handler"""
    return observability.get_langgraph_callback()


# ============================================================================
# CELERY INTEGRATION HELPERS
# ============================================================================

def celery_task_tracer(*args, **kwargs):
    """
    Celery task tracer decorator

    Usage:
        from app.services.observability import celery_task_tracer

        @celery.task
        @celery_task_tracer
        def my_task():
            pass
    """
    def decorator(func):
        return observability.trace_celery_task()(func)
    return decorator


# ============================================================================
# BACKWARD COMPATIBILITY
# ============================================================================

# Alias for backward compatibility
observability_service = observability
session_context = trace_context
