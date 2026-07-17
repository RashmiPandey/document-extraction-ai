"""
Celery task for generating highlighted PDFs (Queue 3)
This task runs in the background after main process completes
"""
import os
import logging
import asyncio
import time
import copy
import shutil
import subprocess
from datetime import datetime, timezone
from sqlalchemy import select
from typing import Optional, Dict, Any, List, Tuple
from pypdf import PdfReader

from app.core.celery import celery as celery_app
from app.db.sync_session import SessionLocal
from app.db.models.file import FileInfo
from app.db.models.ocr_result import OCRResult
from app.db.models.final_result import FinalResult
from app.db.models import UploadStatus, TransactionBlock, Template as TemplateModel
from app.services.highlight_service import highlight_service
from app.core.config import settings
from app.agents.evidence_agent import evidence_extraction_agent, convert_evidence_to_highlight_coordinates, get_structured_coordinates
from app.services.observability import observability, trace_celery_task
from app.tasks.audit_tasks import create_completion_audit_log_task
from app.tasks.file_processing import mark_highlight_failed
from app.utils.template_utils import get_template_name_for_file
from app.utils.transaction_status import update_transaction_status_by_db_id_sync
from app.utils.ocr_only import TEMPLATE_TYPE_OCR_ONLY

logger = logging.getLogger(__name__)
TEMPLATE_COLOR_PALETTE = [
    "#f29563",
    "#63b3f2",
    "#6dcf8b",
    "#f26d7d",
    "#c28cf5",
    "#f2c94c",
]


def _pdf_preflight_readable(pdf_path: str) -> Tuple[bool, str]:
    """
    Verify whether pypdf can parse/read the page tree for this PDF.
    Returns (is_readable, error_message).
    """
    try:
        reader = PdfReader(pdf_path)
        _ = len(reader.pages)
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _repair_pdf_with_ghostscript(source_pdf: str, repaired_pdf: str) -> bool:
    """
    Rebuild a malformed PDF using Ghostscript so pypdf can annotate it.
    """
    gs_bin = shutil.which("gs")
    if not gs_bin:
        logger.warning("[HIGHLIGHT_TASK] Ghostscript binary not found; PDF repair unavailable")
        return False

    cmd = [
        gs_bin,
        "-q",
        "-dNOPAUSE",
        "-dBATCH",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.7",
        f"-sOutputFile={repaired_pdf}",
        source_pdf,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode == 0 and os.path.exists(repaired_pdf) and os.path.getsize(repaired_pdf) > 0:
            is_readable, preflight_error = _pdf_preflight_readable(repaired_pdf)
            if is_readable:
                logger.warning(f"[HIGHLIGHT_TASK] Repaired PDF with Ghostscript: {source_pdf}")
                return True
            logger.warning(
                "[HIGHLIGHT_TASK] Ghostscript produced unreadable PDF: %s",
                preflight_error,
            )
            try:
                os.remove(repaired_pdf)
            except OSError:
                pass

        logger.warning(
            "[HIGHLIGHT_TASK] Ghostscript repair failed (code=%s): %s",
            result.returncode,
            (result.stderr or result.stdout or "").strip(),
        )
    except Exception as exc:
        logger.warning(f"[HIGHLIGHT_TASK] Ghostscript repair exception: {exc}")

    return False


def _prepare_pdf_for_pypdf_highlighting(pdf_path: str, repaired_pdf_path: str) -> str:
    """
    Return a pypdf-readable PDF path, repairing with Ghostscript if needed.
    """
    is_readable, preflight_error = _pdf_preflight_readable(pdf_path)
    if is_readable:
        return pdf_path

    logger.warning(
        f"[HIGHLIGHT_TASK] PDF preflight failed: {preflight_error}. "
        f"Attempting Ghostscript repair fallback."
    )
    if os.path.exists(repaired_pdf_path):
        try:
            os.remove(repaired_pdf_path)
        except OSError:
            pass

    repaired_ok = _repair_pdf_with_ghostscript(pdf_path, repaired_pdf_path)
    if not repaired_ok:
        raise RuntimeError(f"Ghostscript PDF repair failed after pypdf preflight error: {preflight_error}")

    is_readable_after_repair, preflight_error_after_repair = _pdf_preflight_readable(repaired_pdf_path)
    if not is_readable_after_repair:
        raise RuntimeError(f"PDF unreadable after Ghostscript repair: {preflight_error_after_repair}")

    logger.info(f"[HIGHLIGHT_TASK] Using Ghostscript-repaired PDF for highlighting: {repaired_pdf_path}")
    return repaired_pdf_path


def flatten_extracted_json(merged_data: dict) -> dict:
    """Flatten nested template structure to simple field: value format."""
    flat_json = {}
    if "document_output" in merged_data:
        document_output = merged_data["document_output"]
        for category_name, category_value in document_output.items():
            if category_value: flat_json[category_name] = category_value
        return flat_json
    
    for category_name, category_data in merged_data.items():
        if category_name in [
            "file_id",
            "document_id",
            "template_id",
            "template_name",
            "template_type",
            "processing_mode",
            "transaction_id",
            "templates",
            "failed_templates",
            "combined_highlighted_pdf_path",
        ]:
            continue
        if isinstance(category_data, dict) and "value" in category_data:
            flat_json[category_name] = category_data["value"]
        else:
            flat_json[category_name] = category_data
    return flat_json


def evidence_has_text(evidence: Any) -> bool:
    """Return True if evidence contains at least one non-empty evidence_text."""
    if isinstance(evidence, dict):
        evidence_text = evidence.get("evidence_text")
        if isinstance(evidence_text, str) and evidence_text.strip():
            return True
        return any(evidence_has_text(value) for value in evidence.values())
    if isinstance(evidence, list):
        return any(evidence_has_text(item) for item in evidence)
    return False


def field_coordinates_have_evidence(field_coordinates: Dict[str, List[Dict[str, Any]]]) -> bool:
    for coordinate_items in field_coordinates.values():
        for item in coordinate_items:
            evidence_text = item.get("evidence_text")
            if isinstance(evidence_text, str) and evidence_text.strip():
                return True
    return False


def _template_color(template_id: int, index: int) -> str:
    if template_id:
        return TEMPLATE_COLOR_PALETTE[template_id % len(TEMPLATE_COLOR_PALETTE)]
    return TEMPLATE_COLOR_PALETTE[index % len(TEMPLATE_COLOR_PALETTE)]


def _field_coordinates_from_evidence(evidence: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    field_coordinates: Dict[str, List[Dict[str, Any]]] = {}
    for category, evidence_items in evidence.items():
        if not isinstance(evidence_items, list):
            continue
        for item in evidence_items:
            evidence_text = item.get("evidence_text", "")
            page_number = item.get("page_number", 1)
            section = item.get("section", "")
            if evidence_text:
                if category not in field_coordinates:
                    field_coordinates[category] = []
                field_coordinates[category].append({
                    "evidence_text": evidence_text,
                    "page_number": page_number,
                    "section": section,
                    "value": item.get("value", ""),
                    "source": "extraction_v2.5"
                })
    return field_coordinates


def _coordinates_to_sources(
    coordinates_collected: Dict[str, List[Dict[str, Any]]],
    colors_collected: Dict[str, str]
) -> Dict[str, Any]:
    document_sources_coordinates: Dict[str, Any] = {}
    for category, coord_list in coordinates_collected.items():
        evidence_map: Dict[Tuple[str, str, int, str], Dict[str, Any]] = {}
        for coord in coord_list:
            key = (
                coord.get("value", ""),
                coord.get("evidence_text", ""),
                coord.get("page", 0),
                coord.get("section", ""),
            )
            if key not in evidence_map:
                evidence_map[key] = {
                    "value": coord.get("value", ""),
                    "page": coord.get("page", 0),
                    "section": coord.get("section", ""),
                    "evidence_text": coord.get("evidence_text", ""),
                    "highlights": [],
                    "_seen_bboxes": set(),
                }
            bbox = coord.get("bbox", [])
            bbox_key = tuple(bbox) if bbox else ()
            if bbox_key and bbox_key not in evidence_map[key]["_seen_bboxes"]:
                evidence_map[key]["_seen_bboxes"].add(bbox_key)
                evidence_map[key]["highlights"].append({"bbox": bbox})

        for item in evidence_map.values():
            item.pop("_seen_bboxes", None)

        document_sources_coordinates[category] = {
            "color": colors_collected.get(category, ""),
            "evidence": list(evidence_map.values())
        }
    return document_sources_coordinates


def mark_completed_without_highlighting(db, file: FileInfo, reason: str) -> None:
    old_status = file.upload_status
    file.upload_status = UploadStatus.completed
    file.completed_at = datetime.now(timezone.utc)
    file.updated_at = file.completed_at
    db.commit()

    logger.info(f"[Queue-3] File {file.id} marked as COMPLETED without highlighting: {reason}")

    try:
        if file.block_id:
            raw_tx_id = db.scalar(select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id))
            if raw_tx_id is not None:
                update_transaction_status_by_db_id_sync(int(raw_tx_id))
    except Exception as tx_e:
        logger.error(f"Transaction update failed: {tx_e}")

    try:
        from app.tasks.aida_notification_task import notify_aida_document_status_task
        notify_aida_document_status_task.delay(file.id)
    except Exception as e:
        logger.warning(f"[AIDA] Failed to queue 'completed' notification for file {file.id}: {e}")

    try:
        from app.tasks.aida_notification_task import notify_aida_process_report_task
        notify_aida_process_report_task.delay(file.id, success=True)
    except Exception:
        pass

    try:
        template_name = get_template_name_for_file(db, file)
        create_completion_audit_log_task.apply_async(args=[
            file.user_id, file.id, 'COMPLETED', template_name,
            old_status.value if old_status else None, 'completed',
            file.completed_at.isoformat(), file.trace_id
        ])
    except Exception:
        pass


@celery_app.task(name="generate_highlighted_pdf", bind=True, max_retries=1, queue="highlight_queue", default_retry_delay=settings.highlight_default_retry_delay)
@trace_celery_task("generate_highlighted_pdf")
def generate_highlighted_pdf_task(
    self,
    file_id: int,
    session_id: Optional[str] = None,
    enqueued_at_iso: Optional[str] = None,
) -> None:
    """
    Celery task to generate a highlighted version of the processed PDF.
    """
    db = SessionLocal()
    task_started_monotonic = time.monotonic()
    repaired_pdf_path = None
    try:
        logger.info("=" * 80)
        logger.info(f"[Queue-3] STARTING HIGHLIGHTING TASK FOR FILE {file_id}")
        logger.info("=" * 80)

        file = db.get(FileInfo, file_id)
        if not file:
            logger.error(f"File {file_id} not found")
            return

        queue_wait_seconds = None
        if enqueued_at_iso:
            try:
                normalized = enqueued_at_iso.replace("Z", "+00:00")
                enqueued_dt = datetime.fromisoformat(normalized)
                if enqueued_dt.tzinfo is None:
                    enqueued_dt = enqueued_dt.replace(tzinfo=timezone.utc)
                queue_wait_seconds = (datetime.now(timezone.utc) - enqueued_dt.astimezone(timezone.utc)).total_seconds()
            except Exception as parse_error:
                logger.warning(f"[Queue-3] Failed to parse enqueued_at_iso for file {file_id}: {parse_error}")

        if queue_wait_seconds is None and file.upload_status == UploadStatus.processed and file.updated_at is not None:
            queue_wait_seconds = (datetime.now(timezone.utc) - file.updated_at).total_seconds()
        logger.info(
            f"[Queue-3] Highlight task context for file {file_id}: "
            f"status={file.upload_status.value}, queue_wait_seconds={queue_wait_seconds}"
        )

        final_result = db.execute(select(FinalResult).where(FinalResult.file_id == file_id)).scalar_one_or_none()
        merged_data = final_result.merged_data if final_result and final_result.merged_data else {}
        extraction_metadata = final_result.extraction_metadata if final_result and final_result.extraction_metadata else {}
        flat_extracted_json = flatten_extracted_json(merged_data)
        v25_evidence = extraction_metadata.get("evidence", {})
        extraction_has_evidence_text = evidence_has_text(v25_evidence)

        if (
            isinstance(merged_data, dict)
            and (
                merged_data.get("template_type") == TEMPLATE_TYPE_OCR_ONLY
                or merged_data.get("processing_mode") == TEMPLATE_TYPE_OCR_ONLY
            )
        ):
            mark_completed_without_highlighting(
                db,
                file,
                "ocr-only template result does not require highlighting",
            )
            return

        if (
            not flat_extracted_json
            and not extraction_has_evidence_text
            and not isinstance(merged_data.get("templates"), list)
        ):
            mark_completed_without_highlighting(
                db,
                file,
                "empty extraction JSON and empty evidence",
            )
            return

        # Fetch OCR data for matching (multiple pages)
        ocr_records = db.execute(
            select(OCRResult).where(OCRResult.file_id == file_id).order_by(OCRResult.page_number)
        ).scalars().all()
        
        if not ocr_records:
            logger.error(f"[Queue-3] No OCR results found for file {file_id}; marking highlight_failed")
            mark_highlight_failed(db, file, "No OCR results found for highlighting", "highlight_input")
            return

        # Reconstruct ocr_pages in the format expected by Evidence Agent
        ocr_pages = []
        for r in ocr_records:
            page_data = {
                "page_number": r.page_number,
                "text": r.extracted_text,
            }
            if r.word_coordinates:
                # Coordinates include 'words' and 'image_dimensions'
                page_data["words"] = r.word_coordinates.get("words", [])
                page_data["image_dimensions"] = r.word_coordinates.get("image_dimensions", {})
            else:
                page_data["words"] = []
                page_data["image_dimensions"] = {}
            ocr_pages.append(page_data)

        ocr_data_for_matching = {"pages": ocr_pages}

        # Multi-template combined mode:
        # merged_data = {file_id, document_id, transaction_id, templates:[...], failed_templates:[...]}
        if isinstance(merged_data.get("templates"), list):
            updated_merged_data = copy.deepcopy(merged_data)
            templates = updated_merged_data.get("templates", [])
            successful_results = [r for r in templates if isinstance(r, dict) and r.get("run_status") == "completed"]
            if not successful_results:
                mark_completed_without_highlighting(
                    db,
                    file,
                    "no successful template results for combined highlight",
                )
                return

            template_run_metadata = extraction_metadata.get("template_runs", []) if isinstance(extraction_metadata, dict) else []
            metadata_by_template_id: Dict[int, Dict[str, Any]] = {}
            for run_meta in template_run_metadata:
                if not isinstance(run_meta, dict):
                    continue
                try:
                    run_template_id = int(run_meta.get("template_id") or 0)
                except Exception:
                    run_template_id = 0
                metadata_by_template_id[run_template_id] = run_meta.get("extraction_metadata", {}) or {}

            active_highlight_service = highlight_service
            if settings.ocr_provider.lower().strip() in ("paddle_vl", "paddle_vl_tesseract"):
                from app.services.highlight_service_vl import highlight_service_vl
                active_highlight_service = highlight_service_vl
                logger.info(
                    f"[HIGHLIGHT_TASK] Using VL highlight service (provider={settings.ocr_provider}, draw_rect + LOC scaling)"
                )

            pdf_path = file.file_path
            repaired_pdf_path = f"{pdf_path}.repaired"
            highlight_input_pdf_path = None
            combined_any_highlight = False

            for result_index, template_result in enumerate(successful_results):
                template_id = int(template_result.get("template_id") or 0)
                template_name = str(template_result.get("template_name") or "")
                if (
                    template_result.get("template_type") == TEMPLATE_TYPE_OCR_ONLY
                    or template_result.get("processing_mode") == TEMPLATE_TYPE_OCR_ONLY
                ):
                    logger.info(
                        f"[HIGHLIGHT_TASK] Skipping OCR-only template_id={template_id} "
                        f"template_name='{template_name}'"
                    )
                    template_result["document_sources_coordinates"] = {}
                    continue
                template_output = template_result.get("document_output") or {}
                template_metadata = metadata_by_template_id.get(template_id, {})
                template_evidence = template_metadata.get("evidence", {}) if isinstance(template_metadata, dict) else {}
                current_pages = template_metadata.get("current_pages", []) if isinstance(template_metadata, dict) else []
                prompt_version = str(template_metadata.get("prompt_version", "") if isinstance(template_metadata, dict) else "")

                flat_extracted_json = {
                    str(category_name): category_value
                    for category_name, category_value in template_output.items()
                    if category_value
                }
                field_coordinates = _field_coordinates_from_evidence(template_evidence)

                if not flat_extracted_json and not field_coordinates_have_evidence(field_coordinates):
                    logger.info(
                        f"[HIGHLIGHT_TASK] Skipping template_id={template_id} template_name='{template_name}' "
                        f"because extracted output/evidence is empty"
                    )
                    template_result["document_sources_coordinates"] = {}
                    continue

                if flat_extracted_json and not field_coordinates_have_evidence(field_coordinates):
                    logger.warning(
                        f"[HIGHLIGHT_TASK] template_id={template_id} has extracted values but no evidence. "
                        f"Keeping empty coordinates."
                    )
                    template_result["document_sources_coordinates"] = {}
                    continue

                temp_highlighted_path = f"{pdf_path}.highlighted"
                strict_mode = prompt_version in ("v2.7", "dv1")
                template_color = _template_color(template_id, result_index)
                category_colors = {}
                if template_id:
                    template_obj = db.get(TemplateModel, template_id)
                    if template_obj and template_obj.template:
                        for category_name, category_list in template_obj.template.items():
                            if isinstance(category_list, list) and category_list:
                                category_color = category_list[0].get("color")
                                if category_color:
                                    category_colors[category_name] = category_color

                for category_name in flat_extracted_json.keys():
                    category_colors.setdefault(category_name, template_color)

                if highlight_input_pdf_path is None:
                    highlight_input_pdf_path = _prepare_pdf_for_pypdf_highlighting(pdf_path, repaired_pdf_path)

                pdf_path_for_template = pdf_path if combined_any_highlight else highlight_input_pdf_path
                highlighted_pdf_path = active_highlight_service.highlight_document(
                    pdf_path=pdf_path_for_template,
                    extracted_data=flat_extracted_json,
                    ocr_results=ocr_pages,
                    output_path=temp_highlighted_path,
                    source_notes={},
                    field_coordinates=field_coordinates,
                    current_pages=current_pages if isinstance(current_pages, list) else [],
                    strict_page_only=strict_mode,
                    category_colors=category_colors
                )

                coordinates_collected = {}
                colors_collected = {}
                if isinstance(highlighted_pdf_path, tuple):
                    if len(highlighted_pdf_path) == 3:
                        highlighted_pdf_path, coordinates_collected, colors_collected = highlighted_pdf_path
                    elif len(highlighted_pdf_path) == 2:
                        highlighted_pdf_path, coordinates_collected = highlighted_pdf_path

                if os.path.exists(temp_highlighted_path):
                    os.replace(temp_highlighted_path, pdf_path)
                    combined_any_highlight = True
                else:
                    logger.warning(
                        f"[HIGHLIGHT_TASK] No highlighted output created for template_id={template_id}, "
                        f"template_name='{template_name}'"
                    )
                template_result["document_sources_coordinates"] = _coordinates_to_sources(
                    coordinates_collected,
                    colors_collected,
                )

            if not combined_any_highlight:
                mark_completed_without_highlighting(
                    db,
                    file,
                    "combined mode had no evidence to draw",
                )
                return

            old_status = file.upload_status
            is_review_required = bool(extraction_metadata.get("review_required"))
            file.upload_status = UploadStatus.review_required if is_review_required else UploadStatus.completed
            file.completed_at = datetime.now(timezone.utc)
            file.updated_at = file.completed_at
            logger.info(
                "[Queue-3] File %s final status → %s (review_required=%s)",
                file_id, file.upload_status.value, is_review_required
            )

            updated_merged_data["templates"] = templates
            updated_merged_data.pop("results", None)
            if final_result:
                final_result.merged_data = updated_merged_data
            db.commit()

            logger.info(f"[Queue-3] Combined multi-template highlight completed for file {file_id}")
            logger.info(
                f"[Queue-3] Highlight task latency for file {file_id}: "
                f"duration_seconds={time.monotonic() - task_started_monotonic:.3f}"
            )

            try:
                if file.block_id:
                    raw_tx_id = db.scalar(select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id))
                    if raw_tx_id is not None:
                        update_transaction_status_by_db_id_sync(int(raw_tx_id))
            except Exception as tx_e:
                logger.error(f"Transaction update failed: {tx_e}")

            try:
                from app.tasks.aida_notification_task import notify_aida_document_status_task
                notify_aida_document_status_task.delay(file_id)
            except Exception as e:
                logger.warning(f"[AIDA] Failed to queue 'completed' notification for file {file_id}: {e}")

            try:
                from app.tasks.aida_notification_task import notify_aida_process_report_task
                notify_aida_process_report_task.delay(file_id, success=True)
            except Exception:
                pass

            try:
                template_name = get_template_name_for_file(db, file)
                audit_action = 'REVIEW_REQUIRED' if is_review_required else 'COMPLETED'
                create_completion_audit_log_task.apply_async(args=[
                    file.user_id, file.id, audit_action, template_name,
                    old_status.value if old_status else None, file.upload_status.value,
                    file.completed_at.isoformat(), file.trace_id
                ])
            except Exception:
                pass
            return

        # Check if v2.5 evidence exists in extraction_metadata
        prompt_version = extraction_metadata.get("prompt_version", "")
        prompt_selection_reason = extraction_metadata.get("prompt_selection_reason", "")
        prompt_selection_confidence = extraction_metadata.get("prompt_selection_confidence", 0.0)
        prompt_selection_latency_ms = extraction_metadata.get("prompt_selection_latency_ms", 0)
        current_pages = extraction_metadata.get("current_pages", [])
        logger.info(
            f"[HIGHLIGHT_TASK] Prompt version from extraction_metadata: {prompt_version} "
            f"(reason={prompt_selection_reason}, confidence={prompt_selection_confidence}, "
            f"selector_latency_ms={prompt_selection_latency_ms})"
        )
        
        if prompt_version in ("v2.5", "v2.6", "v2.7", "dv1"):
            if not extraction_has_evidence_text:
                logger.error(f"[Queue-3] Extracted data exists without evidence text for file {file_id}; marking highlight_failed")
                mark_highlight_failed(db, file, "Extracted JSON exists but evidence text is empty", "highlight_input")
                return

            # v2.5 path: Skip evidence agent - use evidence from extraction
            logger.info(f"[HIGHLIGHT_TASK] v2.5 mode: Using evidence from extraction_metadata")
            logger.info(f"[HIGHLIGHT_TASK]   Evidence categories: {len(v25_evidence)}")
            logger.info(f"[HIGHLIGHT_TASK]   Current pages: {current_pages}")
            
            # Convert v2.5 evidence format to field_coordinates
            # Evidence is {category: [{evidence_text, page_number, section, value}]}
            field_coordinates = {}
            for category, evidence_items in v25_evidence.items():
                if not isinstance(evidence_items, list):
                    continue
                for item in evidence_items:
                    evidence_text = item.get("evidence_text", "")
                    page_number = item.get("page_number", 1)
                    section = item.get("section", "")
                    if evidence_text:
                        if category not in field_coordinates:
                            field_coordinates[category] = []
                        field_coordinates[category].append({
                            "evidence_text": evidence_text,
                            "page_number": page_number,
                            "section": section,
                            "value": item.get("value", ""),
                            "source": "extraction_v2.5"
                        })
            
            logger.info(f"[HIGHLIGHT_TASK]   Field coordinates prepared: {len(field_coordinates)} categories")
        else:
            # Legacy path: Run Evidence Agent (LLM call)
            logger.info(f"[HIGHLIGHT_TASK] Legacy mode: Running evidence_extraction_agent")
            evidence_result = {"field_evidence": []}
            if getattr(settings, 'enable_evidence_agent', True):
                try:
                    evidence_result = asyncio.run(evidence_extraction_agent(
                        extracted_json=flat_extracted_json,
                        ocr_pages=ocr_pages,
                        template_fields=list(flat_extracted_json.keys()),
                        file_id=file_id
                    ))
                except Exception as e:
                    logger.error(f"[HIGHLIGHT_TASK] Evidence Agent failed: {e}")

            # Convert evidence to coordinates
            field_coordinates = convert_evidence_to_highlight_coordinates(
                field_evidence=evidence_result.get("field_evidence", []),
                ocr_pages=ocr_pages,
                highlight_service=highlight_service
            )
            
            # Generate structured coordinates for DB storage
            document_sources_coordinates = get_structured_coordinates(
                field_evidence=evidence_result.get("field_evidence", []),
                ocr_pages=ocr_pages,
                highlight_service=highlight_service,
                template_fields=list(flat_extracted_json.keys())
            )
            current_pages = []  # Legacy: no page filter

        if flat_extracted_json and not field_coordinates_have_evidence(field_coordinates):
            logger.error(f"[Queue-3] No evidence text available for extracted data in file {file_id}; marking highlight_failed")
            mark_highlight_failed(db, file, "Extracted JSON exists but evidence text is empty", "highlight_input")
            return

        # STEP 2: Apply highlights
        # file.file_path is always a PDF (originals converted before storage)
        pdf_path = file.file_path
        repaired_pdf_path = f"{pdf_path}.repaired"
        highlight_input_pdf_path = _prepare_pdf_for_pypdf_highlighting(pdf_path, repaired_pdf_path)
        
        temp_highlighted_path = f"{pdf_path}.highlighted"
        active_highlight_service = highlight_service

        # Route to VL-specific highlight service if using a VL OCR provider
        if settings.ocr_provider.lower().strip() in ("paddle_vl", "paddle_vl_tesseract"):
            from app.services.highlight_service_vl import highlight_service_vl
            active_highlight_service = highlight_service_vl
            logger.info(
                f"[HIGHLIGHT_TASK] Using VL highlight service (provider={settings.ocr_provider}, draw_rect + LOC scaling)"
            )
        
        # v2.7/dv1: Strict agentic highlighting - only highlight on the exact page from evidence
        strict_mode = prompt_version in ("v2.7", "dv1")
        if strict_mode:
            logger.info(
                f"[HIGHLIGHT_TASK] {prompt_version} strict mode enabled - highlights will only appear on exact evidence pages, no cross-page fallback"
            )
        
        # Extact category colors from the template if present
        category_colors = {}
        if file.template_id:
            template_obj = db.get(TemplateModel, file.template_id)
            if template_obj and template_obj.template:
                for category_name, category_list in template_obj.template.items():
                    if isinstance(category_list, list) and len(category_list) > 0:
                        color = category_list[0].get("color")
                        if color:
                            category_colors[category_name] = color
        
        highlighted_pdf_path = active_highlight_service.highlight_document(
            pdf_path=highlight_input_pdf_path,
            extracted_data=flat_extracted_json,
            ocr_results=ocr_pages,
            output_path=temp_highlighted_path,
            source_notes={},
            field_coordinates=field_coordinates,
            current_pages=current_pages,
            strict_page_only=strict_mode,
            category_colors=category_colors
        )
        
        # Handle return: highlight_document returns (output_path, coordinates_collected, colors_collected)
        coordinates_collected = {}
        colors_collected = {}
        if isinstance(highlighted_pdf_path, tuple):
            if len(highlighted_pdf_path) == 3:
                highlighted_pdf_path, coordinates_collected, colors_collected = highlighted_pdf_path
            elif len(highlighted_pdf_path) == 2:
                highlighted_pdf_path, coordinates_collected = highlighted_pdf_path
        
        # Build document_sources_coordinates from collected coordinates
        # Groups highlights by category → evidence_text → list of bboxes
        document_sources_coordinates = {}
        for category, coord_list in coordinates_collected.items():
            # Group by evidence_text to avoid duplicates
            evidence_map = {}
            for coord in coord_list:
                key = (coord.get("value", ""), coord.get("evidence_text", ""), coord.get("page", 0), coord.get("section", ""))
                if key not in evidence_map:
                    evidence_map[key] = {
                        "value": coord.get("value", ""),
                        "page": coord.get("page", 0),
                        "section": coord.get("section", ""),
                        "evidence_text": coord.get("evidence_text", ""),
                        "highlights": [],
                        "_seen_bboxes": set()  # Track unique bboxes
                    }
                bbox = coord.get("bbox", [])
                bbox_key = tuple(bbox) if bbox else ()
                if bbox_key and bbox_key not in evidence_map[key]["_seen_bboxes"]:
                    evidence_map[key]["_seen_bboxes"].add(bbox_key)
                    evidence_map[key]["highlights"].append({"bbox": bbox})
            
            # Clean up internal tracking and build output
            for item in evidence_map.values():
                item.pop("_seen_bboxes", None)
            
            document_sources_coordinates[category] = {
                "color": colors_collected.get(category, ""),
                "evidence": list(evidence_map.values())
            }
        
        if os.path.exists(temp_highlighted_path):
            os.replace(temp_highlighted_path, pdf_path)
            
            # Final Status Update
            old_status = file.upload_status
            is_review_required = bool(extraction_metadata.get("review_required"))
            file.upload_status = UploadStatus.review_required if is_review_required else UploadStatus.completed
            file.completed_at = datetime.now(timezone.utc)
            file.updated_at = file.completed_at
            logger.info(
                "[Queue-3] File %s final status → %s (review_required=%s)",
                file_id, file.upload_status.value, is_review_required
            )
            
            # Update FinalResult with coordinates
            if document_sources_coordinates:
                # Merge into existing data
                current_data = final_result.merged_data.copy() if final_result.merged_data else {}
                current_data["document_sources_coordinates"] = document_sources_coordinates
                final_result.merged_data = current_data
                logger.info(f"[Queue-3] Appended document_sources_coordinates to FinalResult for file {file_id}")

            db.commit()
            logger.info(f"[Queue-3] File {file_id} marked as COMPLETED and FinalResult updated")
            logger.info(
                f"[Queue-3] Highlight task latency for file {file_id}: "
                f"duration_seconds={time.monotonic() - task_started_monotonic:.3f}"
            )
            logger.info(
                f"[AGENT_TIMING] highlight_agent duration_seconds={time.monotonic() - task_started_monotonic:.3f}"
            )

            # Update Transaction Status (SYNC)
            try:
                if file.block_id:
                    raw_tx_id = db.scalar(select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id))
                    if raw_tx_id is not None:
                        update_transaction_status_by_db_id_sync(int(raw_tx_id))
            except Exception as tx_e:
                logger.error(f"Transaction update failed: {tx_e}")

            # AIDA: Notify document status change to 'completed' (Background)
            try:
                from app.tasks.aida_notification_task import notify_aida_document_status_task
                notify_aida_document_status_task.delay(file_id)
            except Exception as e:
                logger.warning(f"[AIDA] Failed to queue 'completed' notification for file {file_id}: {e}")

            # AIDA process report (Background)
            try:
                from app.tasks.aida_notification_task import notify_aida_process_report_task
                notify_aida_process_report_task.delay(file_id, success=True)
            except Exception: pass

            # Audit completion (Background)
            try:
                template_name = get_template_name_for_file(db, file)
                audit_action = 'REVIEW_REQUIRED' if is_review_required else 'COMPLETED'
                create_completion_audit_log_task.apply_async(args=[
                    file.user_id, file.id, audit_action, template_name,
                    old_status.value if old_status else None, file.upload_status.value,
                    file.completed_at.isoformat(), file.trace_id
                ])
            except Exception: pass
        else:
            raise RuntimeError(f"Highlight service did not create output file: {temp_highlighted_path}")
            
    except Exception as e:
        logger.exception(f"[Queue-3] Highlighting failed for {file_id}: {e}")
        if self.request.retries < self.max_retries:
            raise self.retry(exc=e, countdown=settings.highlight_retry_countdown)

        try:
            file = db.get(FileInfo, file_id)
            if file and file.upload_status == UploadStatus.processed:
                mark_highlight_failed(db, file, str(e), "highlight_generation")
        except Exception as mark_error:
            logger.exception(f"[Queue-3] Failed to mark file {file_id} as highlight_failed: {mark_error}")
    finally:
        if repaired_pdf_path and os.path.exists(repaired_pdf_path):
            try:
                os.remove(repaired_pdf_path)
            except OSError:
                pass
        db.close()
        
