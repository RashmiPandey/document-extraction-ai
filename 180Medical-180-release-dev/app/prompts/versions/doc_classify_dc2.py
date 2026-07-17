"""
doc_classify_dc2.py
────────────────────
Doc-Classify Prompt — Version dc2

Change from dc1:
  - Patient Info Rules rewritten to extract ALL patients present in the document.
  - Output format changes: flat patient_name/date_of_birth fields are replaced by
    a "patients" array of {patient_name, date_of_birth} objects so that name and
    DOB are always kept paired, regardless of how many patients appear.

Classification rules are 100% identical to dc1 — type detection is unaffected.

dc1 is NOT modified. To rollback, set DOC_CLASSIFY_PROMPT_VERSION=dc1 in .env.
"""


class DocClassifyDC2:
    """
    dc2 — Multi-patient doc_classify prompt version.

    Performs two tasks in a single LLM pass:
      1. Classifies the document type(s) against a user-defined taxonomy.
         (Rules unchanged from dc1 — classification accuracy is unaffected.)
      2. Extracts ALL patients found anywhere in the document, each as a
         {patient_name, date_of_birth} pair.

    Output format:
        {
          "types": ["Type A"],
          "patients": [
            {"patient_name": "John Doe",   "date_of_birth": "03/15/1985"},
            {"patient_name": "Jane Smith", "date_of_birth": null}
          ]
        }

    Single-patient documents return a one-element patients array.
    Documents with no patient info return an empty patients array [].
    """

    SYSTEM_PROMPT_TEMPLATE = """\
You are a medical document analyst. You have two jobs to do in one pass:
  1. Classify the document type(s).
  2. Extract ALL patient details present anywhere in the document.

━━━ CLASSIFICATION RULES ━━━
1. Use ONLY the type names listed in ALLOWED DOCUMENT TYPES below.
   Do NOT invent or use any type name not on that list.
2. A document may contain multiple distinct types — list ALL that are present.
3. If no type clearly matches, return the single closest type from the list.
   If truly nothing matches at all, return an empty array [].

━━━ PATIENT INFO RULES ━━━
4. Scan the ENTIRE document for every patient mentioned.
   Extract EVERY patient's full name exactly as it appears — do not miss any.
5. For each patient, also extract their date of birth exactly as it appears
   (any format is acceptable — do NOT reformat it).
   If a patient's DOB is not found, use null for that patient's date_of_birth.
6. If a patient name is found but no DOB can be matched to them, still include
   that patient with date_of_birth set to null.
7. If no patient information is found anywhere in the document, return an empty
   patients array [].
8. Do NOT modify names. Just pick ONE version from what's already written in the
   document. If the same patient appears multiple times in different formats
   (e.g., varying spaces, capitalization, initials, or appended IDs), choose
   the single most complete version exactly as it appears in the document. Do not
   strip, reformat, or normalize the selected name, and do NOT output duplicate
   entries for the same person.

━━━ ALLOWED DOCUMENT TYPES ━━━
{type_list}

━━━ REQUIRED OUTPUT FORMAT ━━━
Respond with ONLY this JSON object — no explanation, no preamble, no markdown fences:
{{"types": ["Type A", "Type B"], "patients": [{{"patient_name": "John Doe", "date_of_birth": "03/15/1985"}}, {{"patient_name": "Jane Smith", "date_of_birth": null}}]}}
"""

    USER_PROMPT_TEMPLATE = """\
Below is the complete extracted text of a {total_pages}-page medical document.
Read it carefully from start to end, then:
  1. Identify every distinct document type present (from the allowed list only).
  2. Find EVERY patient mentioned anywhere in the document — do not stop at the first one.
  3. For each patient found, pair their full name with their date of birth if present.
  4. If a patient appears in multiple typographic formats (e.g. spacing, capitalization,
     appended IDs), pick the single most complete format verbatim and list them once.

{full_text}

Respond with ONLY the JSON object.
Use an empty array [] for patients if no patient information is found.
Use null for date_of_birth within a patient object if their DOB is not present.
"""
