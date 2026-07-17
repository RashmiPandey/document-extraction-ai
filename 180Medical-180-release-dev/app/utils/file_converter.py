"""
File Converter Utility — Converts DOCX and image files to PDF.

Normalizes all input files to PDF format so the rest of the pipeline
(OCR, extraction, highlighting) can operate on a single format.

Supported input types:
  - PDF: returned as-is (no conversion)
  - Images (.jpg, .jpeg, .png): converted via Pillow
  - DOCX (.docx): converted via LibreOffice headless
"""
import os
import logging
import subprocess
import shutil
from PIL import Image

logger = logging.getLogger(__name__)

# Supported file extensions (lowercase, with dot)
SUPPORTED_EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png', '.docx'}
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png'}
DOCX_EXTENSIONS = {'.docx'}


def get_file_type(file_path: str) -> str:
    """
    Determine file type from extension, falling back to magic bytes.
    
    Secure filenames in the pipeline have no extension (e.g. 'fc18c424_2774'),
    so we detect by reading file content headers as a fallback.

    Returns:
        One of: 'pdf', 'image', 'docx', 'unsupported'
    """
    ext = os.path.splitext(file_path)[1].lower()
    if ext == '.pdf':
        return 'pdf'
    elif ext in IMAGE_EXTENSIONS:
        return 'image'
    elif ext in DOCX_EXTENSIONS:
        return 'docx'
    
    # No extension or unrecognized — detect by file content (magic bytes)
    return _detect_type_by_content(file_path)


def _detect_type_by_content(file_path: str) -> str:
    """
    Detect file type by reading magic bytes from file header.
    
    Magic byte signatures:
      - PDF:  %PDF  (25 50 44 46)
      - PNG:  \x89PNG (89 50 4E 47)
      - JPEG: \xFF\xD8\xFF (FF D8 FF)
      - DOCX: PK\x03\x04 (ZIP archive, then check for word/ directory)
    """
    try:
        with open(file_path, 'rb') as f:
            header = f.read(8)
        
        if len(header) < 4:
            return 'unsupported'
        
        # PDF: starts with %PDF
        if header[:4] == b'%PDF':
            return 'pdf'
        
        # PNG: starts with \x89PNG\r\n\x1a\n
        if header[:4] == b'\x89PNG':
            return 'image'
        
        # JPEG: starts with \xFF\xD8\xFF
        if header[:3] == b'\xff\xd8\xff':
            return 'image'
        
        # DOCX (ZIP-based): starts with PK\x03\x04, must contain word/document.xml
        if header[:4] == b'PK\x03\x04':
            try:
                import zipfile
                with zipfile.ZipFile(file_path, 'r') as zf:
                    if 'word/document.xml' in zf.namelist():
                        return 'docx'
            except (zipfile.BadZipFile, FileNotFoundError):
                pass
        
        logger.warning(f"[FILE_CONVERTER] Unknown file type for: {file_path} "
                       f"(header: {header[:8].hex()})")
        return 'unsupported'
        
    except Exception as e:
        logger.error(f"[FILE_CONVERTER] Failed to read file header: {e}")
        return 'unsupported'


def is_supported_file(filename: str) -> bool:
    """Check if a filename has a supported extension."""
    ext = os.path.splitext(filename)[1].lower()
    return ext in SUPPORTED_EXTENSIONS


def convert_image_to_pdf(image_path: str, output_path: str) -> str:
    """
    Convert an image file to PDF using Pillow.

    The image is embedded in the PDF at its original resolution,
    producing identical OCR results to processing the image directly.
    """
    logger.info(f"[FILE_CONVERTER] Converting image to PDF: {image_path}")

    try:
        img = Image.open(image_path)

        # Convert RGBA/palette images to RGB (PDF doesn't support alpha)
        if img.mode in ('RGBA', 'LA', 'P'):
            img = img.convert('RGB')

        img.save(output_path, 'PDF', resolution=300)
        logger.info(f"[FILE_CONVERTER] Image converted successfully: {output_path} "
                     f"({img.size[0]}x{img.size[1]}px)")
        return output_path

    except Exception as e:
        logger.error(f"[FILE_CONVERTER] Image conversion failed: {e}")
        raise RuntimeError(f"Failed to convert image to PDF: {e}")


def convert_docx_to_pdf(docx_path: str, output_dir: str) -> str:
    """
    Convert a DOCX file to PDF using LibreOffice headless.

    LibreOffice produces high-fidelity PDFs that preserve tables,
    headers, footers, and formatting — critical for medical documents.

    Args:
        docx_path: Path to the .docx file
        output_dir: Directory where the output PDF will be written

    Returns:
        Path to the generated PDF
    """
    logger.info(f"[FILE_CONVERTER] Converting DOCX to PDF: {docx_path}")

    # Verify LibreOffice is available
    lo_path = shutil.which('libreoffice') or shutil.which('soffice')
    if not lo_path:
        raise RuntimeError(
            "LibreOffice is not installed. Install with: sudo apt install libreoffice-writer"
        )

    try:
        result = subprocess.run(
            [
                lo_path,
                '--headless',
                '--convert-to', 'pdf',
                '--outdir', output_dir,
                docx_path
            ],
            capture_output=True,
            text=True,
            timeout=120  # 2 minute timeout per document
        )

        if result.returncode != 0:
            logger.error(f"[FILE_CONVERTER] LibreOffice stderr: {result.stderr}")
            raise RuntimeError(f"LibreOffice conversion failed: {result.stderr}")

        # LibreOffice outputs the PDF with the same base name in the output dir
        base_name = os.path.splitext(os.path.basename(docx_path))[0]
        lo_output_path = os.path.join(output_dir, f"{base_name}.pdf")

        if not os.path.exists(lo_output_path):
            raise RuntimeError(
                f"LibreOffice did not produce expected output: {lo_output_path}"
            )

        logger.info(f"[FILE_CONVERTER] DOCX converted successfully: {lo_output_path}")
        return lo_output_path

    except subprocess.TimeoutExpired:
        raise RuntimeError("LibreOffice conversion timed out (>120s)")
    except Exception as e:
        logger.error(f"[FILE_CONVERTER] DOCX conversion failed: {e}")
        raise RuntimeError(f"Failed to convert DOCX to PDF: {e}")


def convert_to_pdf(file_path: str) -> str:
    """
    Convert a file to PDF if needed. PDFs are returned as-is.

    The converted PDF is saved alongside the original with a
    '.converted.pdf' suffix to avoid overwriting.

    Args:
        file_path: Path to the input file

    Returns:
        Path to the PDF (either original or converted)

    Raises:
        RuntimeError: If conversion fails
        ValueError: If file type is unsupported
    """
    file_type = get_file_type(file_path)

    if file_type == 'pdf':
        logger.info(f"[FILE_CONVERTER] File is already PDF: {file_path}")
        return file_path

    if file_type == 'unsupported':
        raise ValueError(f"Unsupported file type: {file_path}")

    # Output path: append .converted.pdf to original path
    output_path = file_path + '.converted.pdf'

    # Skip if already converted
    if os.path.exists(output_path):
        logger.info(f"[FILE_CONVERTER] Using existing conversion: {output_path}")
        return output_path

    if file_type == 'image':
        return convert_image_to_pdf(file_path, output_path)

    elif file_type == 'docx':
        output_dir = os.path.dirname(file_path)
        lo_output = convert_docx_to_pdf(file_path, output_dir)

        # LibreOffice outputs with its own naming; rename to our convention
        if lo_output != output_path:
            shutil.move(lo_output, output_path)

        return output_path

    # Should never reach here
    raise ValueError(f"Unhandled file type: {file_type}")
