# Langfuse Tracing - Input/Output Truncation Fix

## Issue
The Langfuse tracing was not logging the entire input and output of LLM calls. The prompts and responses were being truncated before being sent to Langfuse.

## Root Cause
In `/home/decoders/Desktop/180Medical/app/services/llama_service.py`, the `generate()` method was truncating:
1. **Input prompt** to 2000 characters (line 75)
2. **Output response** to 1000 characters (line 161)

This truncation was happening in the Langfuse span creation and update calls, which meant that Langfuse was only receiving partial data.

## Changes Made

### File: `app/services/llama_service.py`

#### Change 1: Full Prompt Logging (Line 75)
**Before:**
```python
"prompt": prompt[:2000] + "..." if len(prompt) > 2000 else prompt,  # Increased limit for better visibility
```

**After:**
```python
"prompt": prompt,  # Full prompt for complete tracing
```

#### Change 2: Full Response Logging (Line 161)
**Before:**
```python
"response": generated_text[:1000] + "..." if len(generated_text) > 1000 else generated_text,
```

**After:**
```python
"response": generated_text,  # Full response for complete tracing
```

#### Change 3: Added Response Length Metadata (Line 172)
Added `"response_length": len(generated_text)` to metadata for tracking purposes.

## Impact
- ✅ **Full LLM input/output visibility** in Langfuse dashboard
- ✅ **Better debugging** - can see complete prompts and responses
- ✅ **Accurate token counting** - metadata includes full prompt and response lengths
- ✅ **No data loss** - all LLM interactions are fully logged

## Notes
1. The logger still uses truncation for console output (lines 145, 147) to avoid cluttering logs, but uses `logger.debug()` for full content (lines 152-153)
2. The `prompt_preview` in metadata (line 88) is still truncated to 500 chars for quick reference, but the full prompt is in the `input` field
3. Langfuse can handle large payloads, so there's no risk of data loss or performance issues

## Testing
After this fix, you should see:
- Complete prompts in Langfuse "Input" column
- Complete responses in Langfuse "Output" column
- Full token counts in metadata
- All LLM interactions fully traceable

## Related Files
- `app/services/llama_service.py` - Main LLM service with Langfuse integration
- `app/services/observability.py` - Langfuse observability service (no changes needed)
