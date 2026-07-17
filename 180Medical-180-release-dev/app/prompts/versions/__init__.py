"""
Prompt versions for medical extraction
"""
from app.prompts.versions.medical_extraction_v1 import MedicalExtractionV1
from app.prompts.versions.medical_extraction_v2 import MedicalExtractionV2
from app.prompts.versions.medical_extraction_v2_1 import MedicalExtractionV2_1
from app.prompts.versions.medical_extraction_v2_4 import MedicalExtractionV2_4
from app.prompts.versions.medical_extraction_v3 import MedicalExtractionV3
from app.prompts.versions.medical_extraction_v4 import MedicalExtractionV4
from app.prompts.versions.medical_extraction_v5 import MedicalExtractionV5
from app.prompts.versions.medical_extraction_dv1 import MedicalExtractionDV1

__all__ = [
    'MedicalExtractionV1',
    'MedicalExtractionV2', 
    'MedicalExtractionV2_1',
    'MedicalExtractionV2_4',
    'MedicalExtractionV3',
    'MedicalExtractionV4',
    'MedicalExtractionV5',
    'MedicalExtractionDV1'
]
