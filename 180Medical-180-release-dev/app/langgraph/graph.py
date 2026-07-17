"""
LangGraph workflow for document processing - Phase 1: Context Carryforward
Integrates with Celery for async task processing

Flow: OCR → Scan (v2.5 only) → [Mapping Loop] → Validation → END
"""
import logging
import time
from typing import Dict
from langgraph.graph import StateGraph, END
from app.langgraph.state import WorkflowState
from app.langgraph.nodes.agents import ocr_agent, scan_agent, mapping_agent, validation_agent
from app.services.observability import observability, current_trace_context

logger = logging.getLogger(__name__)


def should_continue_mapping(state: WorkflowState) -> str:
    """
    Conditional edge: Determine if we should continue mapping or move to validation
    
    Returns:
        "mapping" - Loop back to mapping agent for next batch
        "validation" - All batches done, move to validation
    """
    current_batch = state["current_batch_index"]
    total_batches = state["total_batches"]
    
    if current_batch < total_batches:
        logger.info(f"More batches to process: {current_batch}/{total_batches} - Looping to mapping")
        return "mapping"
    else:
        logger.info(f"All batches processed: {total_batches}/{total_batches} - Moving to validation")
        return "validation"


def should_continue_after_ocr(state: WorkflowState) -> str:
    """
    Conditional edge: Check if OCR succeeded before passing to downstream agents.

    If the OCR quality gate (or any OCR error) set state['error'], route to END
    immediately so scan/mapping/validation agents are not run on bad data.

    Returns:
        "scan"  - OCR passed, continue normally
        "end"   - OCR failed / quality gate triggered, stop here
    """
    if state.get("error"):
        logger.warning(
            f"[GRAPH] OCR error detected — short-circuiting workflow. Error: {state['error']}"
        )
        return "end"
    return "scan"


def create_workflow() -> StateGraph:
    """
    Create the Phase 1 document processing workflow graph
    
    Flow: OCR → Mapping (loop) → Validation → END
    
    Mapping agent loops until all batches are processed.
    Each iteration carries forward cumulative JSON + context.
    """
    logger.info("Creating document processing workflow (v2.5 compatible)...")
    
    # Create graph
    workflow = StateGraph(WorkflowState)
    
    # Add nodes (agents)
    workflow.add_node("ocr", ocr_agent)
    workflow.add_node("scan", scan_agent)  # v2.5: Page classification
    workflow.add_node("mapping", mapping_agent)
    workflow.add_node("validation", validation_agent)
    
    # Define edges
    workflow.set_entry_point("ocr")
    
    # OCR → conditional: stop immediately on error (quality gate), else continue to scan
    workflow.add_conditional_edges(
        "ocr",
        should_continue_after_ocr,
        {
            "scan": "scan",   # OCR passed → continue
            "end": END,       # OCR quality gate failed → stop here
        }
    )
    
    # Scan → Mapping (first batch)
    workflow.add_edge("scan", "mapping")
    
    # Mapping → Conditional (loop or continue)
    workflow.add_conditional_edges(
        "mapping",
        should_continue_mapping,
        {
            "mapping": "mapping",  # Loop back for next batch
            "validation": "validation"  # All batches done
        }
    )
    
    # Validation → END
    workflow.add_edge("validation", END)
    
    logger.info("Workflow graph created successfully")
    logger.info("Flow: ocr -> [quality gate] -> scan -> [mapping loop] -> validation -> END")
    
    return workflow


# Compile workflow with comprehensive logging
logger.info("Compiling Phase 1 document processing workflow with enhanced logging...")
workflow_graph = create_workflow()

# Create workflow with custom logging
async def enhanced_document_workflow(state: WorkflowState):
    """
    Enhanced workflow wrapper with comprehensive logging and user context
    """
    # Extract user context from state
    user_id = state.get("user_id")
    file_id = state.get("file_id")
    
    # Generate session ID for this workflow execution
    session_id = observability.generate_session_id()
    
    logger.info(f"=== WORKFLOW START ===")
    logger.info(f"File ID: {file_id}")
    logger.info(f"User ID: {user_id}")
    logger.info(f"Session ID: {session_id}")
    logger.info(f"Template fields: {list(state.get('template_config', {}).keys())}")
    logger.info(
        f"Prompt selection (initial): version={state.get('selected_prompt_version', '')}, "
        f"reason={state.get('prompt_selection_reason', '')}, "
        f"confidence={state.get('prompt_selection_confidence', 0.0)}"
    )
    logger.info("=====================")
    
    # Run workflow with comprehensive tracing
    async with observability.trace_context():
        with observability.trace_langgraph_workflow(
            "document_processing", 
            state, 
            user_id=user_id, 
            session_id=session_id
        ) as set_output:
            result = await document_workflow.ainvoke(state)
            set_output(result)
            
            # Log final results
            logger.info(f"=== WORKFLOW COMPLETE ===")
            logger.info(f"File ID: {file_id}")
            logger.info(f"User ID: {user_id}")
            logger.info(f"Session ID: {session_id}")
            logger.info(f"Validation passed: {result.get('validation_passed', False)}")
            logger.info(f"Confidence score: {result.get('confidence_score', 0.0)}")
            logger.info(f"Total pages: {result.get('total_pages', 0)}")
            logger.info(f"Pages per batch: {result.get('pages_per_batch', 2)}")
            logger.info(f"Total batches: {result.get('total_batches', 0)}")
            logger.info(f"Validation errors: {len(result.get('validation_errors', []))}")
            logger.info(f"Final result keys: {list(result.get('merged_result', {}).keys())}")
            logger.info(f"[AGENT_TIMING] summary={result.get('agent_timings', {})}")
            logger.info(
                f"Prompt selection (final): version={result.get('selected_prompt_version', '')}, "
                f"reason={result.get('prompt_selection_reason', '')}, "
                f"confidence={result.get('prompt_selection_confidence', 0.0)}, "
                f"selector_latency_ms={result.get('prompt_selection_latency_ms', 0)}"
            )
            logger.info(f"Processing time: {result.get('processing_time', 0.0):.2f}s")
            logger.info("=========================")
            
            return result

# Helper functions for complete_langgraph_workflow
def _build_workflow_span_input(state: WorkflowState, user_id: int, session_id: str, trace_id: str, file_id: int, file_path: str) -> Dict:
    """Build the Langfuse span input payload for workflow execution."""
    return {
        "workflow_type": "document_processing",
        "workflow_structure": {
            "nodes": ["ocr", "mapping", "validation"],
            "edges": [
                "ocr → mapping",
                "mapping → conditional (loop or validation)",
                "validation → END"
            ],
            "conditional_logic": "should_continue_mapping",
            "batch_processing": True,
            "state_carryforward": True
        },
        "initial_state": {
            "file_id": file_id,
            "user_id": user_id,
            "file_path": file_path,
            "template_config": state.get("template_config", {}),
            "field_descriptions": state.get("field_descriptions", {}),
            "total_pages": state.get("total_pages", 0),
            "pages_per_batch": state.get("pages_per_batch", 2),
            "total_batches": state.get("total_batches", 0),
            "current_batch_index": state.get("current_batch_index", 0),
            "cumulative_json": state.get("cumulative_json", {}),
            "cumulative_context": state.get("cumulative_context", ""),
            "ocr_pages": state.get("ocr_pages", []),
            "batch_results": state.get("batch_results", []),
            "merged_result": state.get("merged_result", {}),
            "validation_passed": state.get("validation_passed", False),
            "validation_errors": state.get("validation_errors", []),
            "confidence_score": state.get("confidence_score", 0.0),
            "processing_time": state.get("processing_time", 0.0),
            "error": state.get("error", ""),
        },
        "user_context": {
            "user_id": user_id,
            "session_id": session_id,
            "trace_id": trace_id,
        },
        "workflow_metadata": {
            "execution_sequence": [
                "OCR Agent: Text extraction from PDF",
                "Mapping Agent: Batch processing with context carryforward", 
                "Validation Agent: Quality validation and restructuring"
            ],
            "state_carryforward": True,
            "batch_processing": True,
            "total_agents": 3,
            "conditional_logic": "should_continue_mapping"
        }
    }


def _build_workflow_span_metadata(state: WorkflowState, user_id: int, session_id: str, trace_id: str) -> Dict:
    """Build the Langfuse span metadata for workflow execution."""
    return {
        "trace_id": trace_id,
        "session_id": session_id,
        "user_id": user_id,
        "workflow_name": "document_processing",
        "type": "langgraph_workflow",
        "agentic_flow": True,
        "total_agents": 3,
        "expected_output": ["validation_passed", "confidence_score", "merged_result"],
        "initial_state_size": len(str(state)),
        "workflow_structure": "ocr → [mapping loop] → validation → END",
        "batch_processing_enabled": True,
        "state_carryforward_enabled": True,
        "conditional_logic": "should_continue_mapping"
    }


def _handle_workflow_success(workflow_span, final_result: Dict, total_duration: float, trace_id: str, session_id: str, user_id: int):
    """Handle successful workflow completion by updating span and recording metrics."""
    if workflow_span and observability.client:
        try:
            workflow_span.update(
                output={
                    "workflow_name": "document_processing",
                    "success": True,
                    "total_duration_ms": int(total_duration * 1000),
                    "final_state": final_result,
                    "final_state_size": len(str(final_result)),
                    "validation_passed": final_result.get("validation_passed", False),
                    "confidence_score": final_result.get("confidence_score", 0.0),
                    "validation_errors": final_result.get("validation_errors", []),
                    "merged_result": final_result.get("merged_result", {}),
                },
                metadata={
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "user_id": user_id,
                    "success": True,
                    "total_duration_ms": int(total_duration * 1000),
                    "workflow_complete": True,
                    "final_state_size": len(str(final_result)),
                    "validation_passed": final_result.get("validation_passed", False),
                    "confidence_score": final_result.get("confidence_score", 0.0),
                    "agents_executed": 3,
                }
            )
            
            # Record workflow success metrics
            observability.client.score(trace_id=trace_id, name="workflow_success", value=1.0)
            observability.client.score(trace_id=trace_id, name="workflow_duration_ms", value=int(total_duration * 1000))
            if final_result.get("confidence_score"):
                observability.client.score(trace_id=trace_id, name="workflow_confidence", value=final_result["confidence_score"])
            
        except Exception as e:
            logger.error(f"Failed to update main workflow span: {e}")


def _handle_workflow_failure(workflow_span, error: Exception, total_duration: float, trace_id: str, session_id: str, user_id: int):
    """Handle workflow failure by updating span and recording metrics."""
    if workflow_span and observability.client:
        try:
            workflow_span.update(
                output={
                    "workflow_name": "document_processing",
                    "error": str(error),
                    "error_type": type(error).__name__,
                    "total_duration_ms": int(total_duration * 1000),
                    "success": False,
                    "workflow_failed": True,
                },
                metadata={
                    "trace_id": trace_id,
                    "session_id": session_id,
                    "user_id": user_id,
                    "success": False,
                    "error": str(error),
                    "error_type": type(error).__name__,
                    "total_duration_ms": int(total_duration * 1000),
                    "workflow_failed": True,
                }
            )
            
            # Record workflow failure metrics
            observability.client.score(trace_id=trace_id, name="workflow_success", value=0.0)
            observability.client.score(trace_id=trace_id, name="workflow_error", value=1.0)
            
        except Exception as span_error:
            logger.error(f"Failed to update main workflow span with error: {span_error}")


# Enhanced workflow using existing LangGraph compiled workflow
async def complete_langgraph_workflow(state: WorkflowState):
    """
    Complete LangGraph workflow using the existing compiled workflow
    This leverages the existing graph structure with nodes and edges
    """
    # Extract user context from state
    user_id = state.get("user_id")
    file_id = state.get("file_id")
    file_path = state.get("file_path", "unknown")
    
    # Generate session ID for this workflow execution
    session_id = observability.generate_session_id()
    trace_id = observability.generate_trace_id()
    
    logger.info(f"=== COMPLETE LANGGRAPH WORKFLOW START ===")
    logger.info(f"File ID: {file_id}")
    logger.info(f"User ID: {user_id}")
    logger.info(f"Session ID: {session_id}")
    logger.info(f"Trace ID: {trace_id}")
    logger.info(f"Template fields: {list(state.get('template_config', {}).keys())}")
    logger.info(
        f"Prompt selection (initial): version={state.get('selected_prompt_version', '')}, "
        f"reason={state.get('prompt_selection_reason', '')}, "
        f"confidence={state.get('prompt_selection_confidence', 0.0)}"
    )
    logger.info("==========================================")
    
    # Set trace context
    observability.set_trace_id(trace_id)
    
    # Create main workflow span with the existing LangGraph workflow
    workflow_span = None
    if observability.client:
        try:
            span_input = _build_workflow_span_input(state, user_id, session_id, trace_id, file_id, file_path)
            span_metadata = _build_workflow_span_metadata(state, user_id, session_id, trace_id)
            
            lf_trace = current_trace_context.get()
            if lf_trace is not None:
                workflow_span = lf_trace.span(
                    name="LangGraph: Complete Document Processing Workflow",
                    input=span_input,
                    metadata=span_metadata
                )
            else:
                workflow_span = observability.client.trace(
                    name="LangGraph: Complete Document Processing Workflow",
                    session_id=session_id,
                    input=span_input,
                    metadata=span_metadata
                )
            
            logger.info("Created main LangGraph workflow span with existing workflow structure")
            
        except Exception as e:
            logger.error(f"Failed to create main workflow span: {e}")
    
    start_time = time.time()
    
    try:
        # Execute the existing compiled LangGraph workflow
        logger.info("Executing existing LangGraph compiled workflow...")
        final_result = await document_workflow.ainvoke(state)
        
        total_duration = time.time() - start_time
        
        logger.info(f"=== COMPLETE LANGGRAPH WORKFLOW SUCCESS ===")
        logger.info(f"File ID: {file_id}")
        logger.info(f"User ID: {user_id}")
        logger.info(f"Session ID: {session_id}")
        logger.info(f"Trace ID: {trace_id}")
        logger.info(f"Total duration: {total_duration:.3f}s")
        logger.info(f"Validation passed: {final_result.get('validation_passed', False)}")
        logger.info(f"Confidence score: {final_result.get('confidence_score', 0.0)}")
        logger.info(f"Total pages: {final_result.get('total_pages', 0)}")
        logger.info(f"Pages per batch: {final_result.get('pages_per_batch', 2)}")
        logger.info(f"Total batches: {final_result.get('total_batches', 0)}")
        logger.info(f"Final result keys: {list(final_result.get('merged_result', {}).keys())}")
        logger.info(f"[AGENT_TIMING] summary={final_result.get('agent_timings', {})}")
        logger.info(
            f"Prompt selection (final): version={final_result.get('selected_prompt_version', '')}, "
            f"reason={final_result.get('prompt_selection_reason', '')}, "
            f"confidence={final_result.get('prompt_selection_confidence', 0.0)}, "
            f"selector_latency_ms={final_result.get('prompt_selection_latency_ms', 0)}"
        )
        logger.info("=============================================")
        
        # Update main workflow span with complete final result
        _handle_workflow_success(workflow_span, final_result, total_duration, trace_id, session_id, user_id)
        
        # End main workflow span
        if workflow_span:
            try:
                workflow_span.end()
            except Exception as e:
                logger.error(f"Failed to end main workflow span: {e}")
        
        return final_result
        
    except Exception as e:
        total_duration = time.time() - start_time
        
        logger.error(f"=== COMPLETE LANGGRAPH WORKFLOW FAILED ===")
        logger.error(f"File ID: {file_id}")
        logger.error(f"User ID: {user_id}")
        logger.error(f"Session ID: {session_id}")
        logger.error(f"Trace ID: {trace_id}")
        logger.error(f"Total duration: {total_duration:.3f}s")
        logger.error(f"Error: {str(e)}")
        logger.error("==========================================")
        
        # Update main workflow span with error
        _handle_workflow_failure(workflow_span, e, total_duration, trace_id, session_id, user_id)
        
        # End main workflow span
        if workflow_span:
            try:
                workflow_span.end()
            except Exception as e:
                logger.error(f"Failed to end main workflow span: {e}")
        
        raise

# Compile the original workflow
document_workflow = workflow_graph.compile()
logger.info("Workflow compiled and ready to use with enhanced logging")

# Export both versions for compatibility
enhanced_document_workflow = enhanced_document_workflow
