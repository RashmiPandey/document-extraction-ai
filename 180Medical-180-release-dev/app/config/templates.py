"""
Template configuration for document processing
"""

# Default catheter template
DEFAULT_CATHETER_TEMPLATE = {
    "patient_id": "",
    "diagnosis": "",
    "permanency": "",
    "frequency": "",
    "coude_justification": ""
}

# Field descriptions
FIELD_DESCRIPTIONS = {
    "patient_id": "Patient MRN or medical record number",
    "diagnosis": "Urinary diagnosis such as retention, incontinence, neurogenic bladder, etc.",
    "permanency": "Evidence that the condition is chronic or will last 90+ days (keywords: chronic, indefinite, ongoing, etc.)",
    "frequency": "How often the patient self-catheterizes (NOT medication frequency). Examples: '4-6 times daily', 'every 4 hours'",
    "coude_justification": "Medical justification for coude catheter - evidence that straight catheter failed or is difficult"
}

# Batch configuration
BATCH_CONFIG = {
    "pages_per_batch": 3,
    "max_batches": 10
}
