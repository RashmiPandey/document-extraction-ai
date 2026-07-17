"""
signature_detection_sd2.py
──────────────────────────
Signature-Detection Visual Scan Prompt — Version sd2

This version:
  - Finds all clinician signatures (just like sd1).
  - Additionally determines if the signature is present in a proper designated signature field
    (e.g., signature line, box, or labeled area like "Physician Signature", "Provider Signature", etc.).
  - Returns two extra fields in the JSON response:
      * in_designated_field (boolean)
      * designated_field_label (string or null)
"""


class SignatureDetectionSD2:
    """
    sd2 — Designated Field visual scan prompt.
    """

    PROMPT = """You are a Medical Records Compliance Specialist validating clinician authorizations for DME (Durable Medical Equipment) and clinical documentation.

Globally scan the entire page image. Determine if a valid authorization by the prescribing clinician or provider is present.

WHAT COUNTS AS A VALID CLINICIAN AUTHORIZATION:
  [A] HANDWRITTEN SIGNATURE — Cursive ink scribble or mark made on a signature line, in a box, or next to clinician labels.
  [B] ELECTRONIC SIGNATURE STATEMENT — A typed statement explicitly stating signing/authorization by a provider (e.g., "Electronically signed by...", "Signed by: [Name]").
  [C] RUBBER STAMP — A stamped ink mark of a provider's name or NPI.
  [D] SYSTEM-GENERATED PORTAL AUTHENTICATION — Explicit EHR verification metadata (e.g., "Status: Signed", "Auth (Verified) by: [Name]").

CRITICAL EXCLUSIONS:
  Do NOT mark "signature_present" as true for:
  - Patient or Representative signatures/consents.
  - Case managers, administrative assistants, fax dispatchers, or cover sheet senders.

FALSE POSITIVE GUARD:
  - A blank signature line with no ink mark or text is NOT signed.
  - A printed or typed doctor name alone without any explicit signing statement or handwritten mark is NOT signed.

DESIGNATED SIGNATURE FIELD CRITERIA:
  A signature is considered to be "in_designated_field" (true) if and only if it is placed exactly in a dedicated signature field, signature line, box, or labeled area meant for the physician/prescriber/provider.
  - Examples of designated labels: "Physician Signature", "Prescriber Sign", "MD/DO Signature", "Provider Signature", "Auth by:", "Signature of Doctor".
  - If a signature or stamp is placed casually in page margins, random text blocks, page headers, fax cover sheets, or any location not labeled/designated for clinician signing, set "in_designated_field" to false.

Return a single JSON object with no markdown formatting:
{
  "signature_present": true or false,
  "signature_type": "handwritten" or "electronic" or "stamp" or "portal_auth" or "none",
  "signer_name": "<Full name>" or null,
  "signing_date": "<Date exactly as it appears on the page>" or null,
  "confidence": <float 0.0 to 1.0>,
  "in_designated_field": true or false,
  "designated_field_label": "<Exact label text found near signature, e.g., 'Physician Signature:' or 'MD Signature'>" or null,
  "evidence": "<Provide the exact quote or describe the exact visual ink mark that confirms the clinician's authorization>"
}"""
