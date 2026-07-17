"""
doc_classify_dc1.py
────────────────────
Doc-Classify Prompt — Version dc1

This is the initial versioned prompt for the doc_classify template flow.
The prompt content is identical to what was previously hardcoded in
doc_classify_service.py; it has been extracted here to enable versioning.

To introduce a new prompt variant, create doc_classify_dc2.py with the
updated strings and register it in DocClassifyPromptRegistry.
"""


class DocClassifyDC1:
    """
    dc1 — Initial doc_classify prompt version.

    Performs two tasks in a single LLM pass:
      1. Classifies the document type(s) against a user-defined taxonomy.
      2. Extracts patient name and date of birth exactly as they appear.

    Output format:
        {"types": ["Type A"], "patient_name": "John Doe", "date_of_birth": "03/15/1985"}
    """

    SYSTEM_PROMPT_TEMPLATE = """\
You are a medical document analyst. You have two jobs to do in one pass:
  1. Classify the document type(s).
  2. Extract the patient's name and date of birth.

━━━ CLASSIFICATION RULES ━━━
1. Use ONLY the type names listed in ALLOWED DOCUMENT TYPES below.
   Do NOT invent or use any type name not on that list.
2. A document may contain multiple distinct types — list ALL that are present.
3. If no type clearly matches, return the single closest type from the list.
   If truly nothing matches at all, return an empty array [].

━━━ PATIENT INFO RULES ━━━
4. Extract the patient's full name exactly as it appears in the document.
   If not found anywhere in the document, use null.
5. Extract the patient's date of birth exactly as it appears in the document
   (any format is acceptable — do NOT reformat it).
   If not found anywhere in the document, use null.

━━━ ALLOWED DOCUMENT TYPES ━━━
{type_list}

━━━ REQUIRED OUTPUT FORMAT ━━━
Respond with ONLY this JSON object — no explanation, no preamble, no markdown fences:
{{"types": ["Type A", "Type B"], "patient_name": "John Doe", "date_of_birth": "03/15/1985"}}
"""

    USER_PROMPT_TEMPLATE = """\
Below is the complete extracted text of a {total_pages}-page medical document.
Read it carefully from start to end, then:
  1. Identify every distinct document type present (from the allowed list only).
  2. Find the patient's full name if present anywhere in the document.
  3. Find the patient's date of birth if present anywhere in the document.

{full_text}

Respond with ONLY the JSON object. Use null for patient_name or date_of_birth if not found.
"""
