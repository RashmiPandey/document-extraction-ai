"""
OCR Service using pytesseract for text extraction from PDFs
"""
import os
import logging
from typing import List, Dict, Tuple
from pdf2image import convert_from_path
import pytesseract
from PIL import Image
import cv2
import numpy as np
from concurrent.futures import ThreadPoolExecutor, as_completed
import multiprocessing

logger = logging.getLogger(__name__)


class OCRService:
    """Service for extracting text from PDF files using Tesseract OCR"""

    # Configuration constants
    _WORKER_CPU_RATIO = 0.8
    
    def __init__(self):
        """Initialize OCR service"""
        from app.core.config import settings
        
        # optimization: Set OpenMP thread limit to 1 for Tesseract
        # This prevents CPU thrashing when running multiple Tesseract instances in parallel
        # On Linux/Server, Tesseract defaults to using multiple threads per process
        os.environ['OMP_THREAD_LIMIT'] = str(settings.ocr_omp_thread_limit)

        # Tesseract configuration
        self.tesseract_config = '--oem 3 --psm 3'  # LSTM engine, auto page segmentation
        
        # PDF to image conversion settings
        self.dpi = settings.ocr_dpi  # Higher DPI = better quality
        self.image_format = 'PNG'
        
        # Parallel processing configuration
        # Calculate workers based on CPU but apply a safety cap
        # Each Tesseract process consumes memory (approx 100-200MB) and CPU
        cpu_count = multiprocessing.cpu_count()
        calculated_workers = int(cpu_count * self._WORKER_CPU_RATIO)
        
        # Cap at configured limit to prevent memory exhaustion/thrashing on large servers
        self.max_workers = max(1, min(settings.ocr_max_workers, calculated_workers))
        
        logger.info(f"OCR Service initialized with {self.max_workers} parallel workers (OMP_THREAD_LIMIT={settings.ocr_omp_thread_limit}, DPI={self.dpi})")

    def get_page_confidence(self, image: Image.Image) -> float:
        """
        Return average OCR confidence for an image using Tesseract (0-100).

        This is used by hybrid OCR providers that rely on Tesseract only for
        confidence scoring while another engine supplies text and coordinates.
        """
        try:
            _, data = self._extract_tesseract_page_data(image)
            avg_confidence = self._calculate_average_confidence(data)
            logger.debug(f"Tesseract page confidence={avg_confidence:.2f}%")
            return round(avg_confidence, 2)
        except Exception as e:
            logger.warning(f"Failed to compute Tesseract confidence: {e}")
            return 0.0
        
    def extract_text_from_pdf(self, pdf_path: str) -> List[Dict[str, any]]:
        """
        Extract text from all pages of a PDF file
        
        Args:
            pdf_path: Path to PDF file
            
        Returns:
            List of dicts with page_number, text, and confidence for each page
            
        Raises:
            FileNotFoundError: If PDF file doesn't exist
            Exception: For OCR processing errors
        """
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")
        
        logger.info(f"Starting OCR extraction for: {pdf_path}")
        
        try:
            # Convert PDF to images
            logger.info(f"Converting PDF to images at {self.dpi} DPI...")
            images = convert_from_path(
                pdf_path,
                dpi=self.dpi,
                fmt=self.image_format
            )
            
            logger.info(f"PDF converted to {len(images)} page images")
            
            # Extract text from each page
            results = []
            for page_num, image in enumerate(images, start=1):
                logger.info(f"Processing page {page_num}/{len(images)}...")
                
                page_result = self._extract_text_from_image(image, page_num)
                results.append(page_result)
                
                logger.info(f"Page {page_num} processed: {len(page_result['text'])} characters extracted")
            
            logger.info(f"OCR extraction complete: {len(results)} pages processed")
            return results
            
        except Exception as e:
            logger.error(f"OCR extraction failed: {str(e)}")
            raise Exception(f"OCR processing error: {str(e)}")
    
    def _preprocess_for_ocr(self, image: Image.Image) -> Image.Image:
        """
        Preprocess image for better Tesseract OCR accuracy on scanned documents.
        
        Pipeline: Grayscale → CLAHE contrast → Median denoise → Otsu binarization
        
        These 4 steps do NOT change image dimensions or pixel positions,
        so word coordinates from image_to_data remain valid for highlighting.
        
        Returns:
            Preprocessed PIL Image (same dimensions as input)
        """
        try:
            # Convert PIL → OpenCV numpy array
            img = np.array(image)
            
            # 1. Grayscale: Remove color noise (scanned forms often have colored backgrounds)
            if len(img.shape) == 3:
                gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            else:
                gray = img
            
            # 2. CLAHE contrast enhancement: Makes faded text readable
            #    clipLimit=2.0 prevents over-amplification, 8x8 tile grid for local adaptation
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            enhanced = clahe.apply(gray)
            
            # 3. Median blur: Removes scanner speckles/dust while preserving text edges
            #    Kernel size 3 = minimal blur, just enough to remove isolated dots
            denoised = cv2.medianBlur(enhanced, 3)
            
            # 4. Otsu's binarization: Adaptive black/white threshold
            #    Tesseract performs best on clean binary images
            _, binary = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            
            # Convert back to PIL Image (same dimensions guaranteed)
            return Image.fromarray(binary)
            
        except Exception as e:
            logger.warning(f"Image preprocessing failed, using raw image: {e}")
            return image

    def _extract_tesseract_page_data(self, image: Image.Image) -> Tuple[Image.Image, Dict[str, List]]:
        """
        Preprocess an image and return the Tesseract OCR data dictionary.

        Keeping this in one helper ensures confidence-only scoring and full OCR
        extraction use the exact same preprocessing and `image_to_data` path.
        """
        processed_image = self._preprocess_for_ocr(image)
        data = pytesseract.image_to_data(
            processed_image,
            output_type=pytesseract.Output.DICT,
            config=self.tesseract_config
        )
        return processed_image, data

    @staticmethod
    def _calculate_average_confidence(data: Dict[str, List]) -> float:
        """Calculate average OCR confidence, ignoring Tesseract's -1 sentinel values."""
        confidences = []
        for conf in data.get('conf', []):
            try:
                conf_int = int(conf)
            except (TypeError, ValueError):
                continue
            if conf_int != -1:
                confidences.append(conf_int)
        return sum(confidences) / len(confidences) if confidences else 0.0
    
    def _extract_text_from_image(self, image: Image.Image, page_number: int) -> Dict[str, any]:
        """
        Extract text from a single image using Tesseract
        
        Args:
            image: PIL Image object
            page_number: Page number (for tracking)
            
        Returns:
            Dict with page_number, text, confidence, words (with coordinates), and image_dimensions
        """
        try:
            # Preprocess image and extract detailed OCR data in one shared path.
            processed_image, data = self._extract_tesseract_page_data(image)
            
            # Extract text from preprocessed image
            text = pytesseract.image_to_string(
                processed_image,
                config=self.tesseract_config
            )
            avg_confidence = self._calculate_average_confidence(data)
            
            # Extract word-level data with bounding boxes for highlighting
            words_with_boxes = []
            for i, word in enumerate(data['text']):
                # Skip empty words and low confidence
                if word.strip() and int(data['conf'][i]) >= 0:
                    words_with_boxes.append({
                        'text': word,
                        'bbox': {
                            'x': data['left'][i],
                            'y': data['top'][i],
                            'width': data['width'][i],
                            'height': data['height'][i]
                        },
                        'confidence': int(data['conf'][i])
                    })
            
            return {
                'page_number': page_number,
                'text': text.strip(),
                'confidence': round(avg_confidence, 2),
                'words': words_with_boxes,  # NEW: Word coordinates for highlighting
                'image_dimensions': {        # NEW: Image dimensions for coordinate conversion
                    'width': image.width,
                    'height': image.height
                }
            }
            
        except Exception as e:
            logger.error(f"Error extracting text from page {page_number}: {str(e)}")
            raise Exception(f"Error extracting text from page {page_number}: {str(e)}") from e
    
    def extract_text_from_image_file(self, image_path: str) -> Tuple[str, float]:
        """
        Extract text from a single image file
        
        Args:
            image_path: Path to image file
            
        Returns:
            Tuple of (extracted_text, confidence)
        """
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Image file not found: {image_path}")
        
        try:
            image = Image.open(image_path)
            result = self._extract_text_from_image(image, 1)
            return result['text'], result['confidence']
            
        except Exception as e:
            logger.error(f"Error processing image {image_path}: {str(e)}")
            raise

    def extract_text_from_pdf_parallel(self, pdf_path: str) -> List[Dict[str, any]]:
        """
        Extract text from PDF pages in parallel using ThreadPoolExecutor
        SAFE for use within LangGraph - avoids nested multiprocessing issues
        Significantly faster for multi-page documents
        
        Args:
            pdf_path: Path to PDF file
            
        Returns:
            List of dicts with page_number, text, confidence, words, and image_dimensions
            
        Raises:
            FileNotFoundError: If PDF file doesn't exist
            Exception: For OCR processing errors
        """
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")
            
        logger.info(f"Starting PARALLEL OCR extraction for: {pdf_path}")
        
        try:
            # Convert PDF to images
            logger.info(f"Converting PDF to images at {self.dpi} DPI...")
            images = convert_from_path(
                pdf_path,
                dpi=self.dpi,
                fmt=self.image_format
            )
            
            logger.info(f"PDF converted to {len(images)} page images. Starting parallel processing with {self.max_workers} threads...")
            
            # Start Langfuse generation for the extraction phase
            from app.services.observability import observability, current_trace_context
            import pytesseract
            
            span = None
            if observability.client:
                try:
                    # Get Tesseract version for metadata
                    try:
                        tess_version = pytesseract.get_tesseract_version()
                    except Exception:
                        tess_version = "unknown"

                    lf_trace = current_trace_context.get()
                    gen_kwargs = dict(
                        name="ocr_parallel_extraction",
                        model=f"tesseract-{tess_version}",
                        input={
                            "pdf_path": pdf_path, 
                            "page_count": len(images),
                            "tesseract_config": self.tesseract_config,
                            "dpi": self.dpi
                        },
                        metadata={
                            "workers": self.max_workers,
                            "tesseract_version": str(tess_version),
                            "dpi": self.dpi,
                            "omp_thread_limit": os.environ.get('OMP_THREAD_LIMIT')
                        }
                    )
                    
                    if lf_trace is not None:
                        span = lf_trace.generation(**gen_kwargs)
                    else:
                        gen_kwargs["session_id"] = observability.get_session_context()
                        standalone_trace = observability.client.trace(
                            name="ocr_standalone", 
                            session_id=gen_kwargs["session_id"]
                        )
                        span = standalone_trace.generation(**gen_kwargs)

                except Exception as e:
                    logger.warning(f"Failed to start OCR span: {e}")

            results = []
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                # Submit tasks - using instance method (thread-safe)
                future_to_page = {}
                for page_num, image in enumerate(images, start=1):
                    future = executor.submit(
                        self._extract_text_from_image,
                        image,
                        page_num
                    )
                    future_to_page[future] = page_num
                
                # Collect results as they complete
                for future in as_completed(future_to_page):
                    page_num = future_to_page[future]
                    try:
                        result = future.result()
                        results.append(result)
                        logger.info(f"Page {page_num} processed successfully - {len(result['text'])} characters extracted")
                    except Exception as exc:
                        logger.error(f"Page {page_num} generated an exception: {exc}")
                        raise exc
            
            # Sort results by page number
            results.sort(key=lambda x: x['page_number'])
            
            # Update and end Langfuse span
            if span:
                try:
                    total_chars = sum(len(r['text']) for r in results)
                    combined_text = "\n\n--- Page Break ---\n\n".join(r['text'] for r in results)
                    
                    span.update(
                        output=combined_text,
                        metadata={
                            "success": True,
                            "total_characters": total_chars, 
                            "pages_processed": len(results)
                        }
                    )
                    span.end()
                except Exception as e:
                    logger.warning(f"Failed to end OCR span: {e}")

            logger.info(f"Parallel OCR extraction complete: {len(results)} pages processed")
            return results
            
        except Exception as e:
            logger.error(f"Parallel OCR extraction failed: {str(e)}", exc_info=True)
            if 'span' in locals() and span:
                try:
                    span.update(output={"error": str(e)}, metadata={"success": False})
                    span.end()
                except Exception as span_err:
                    logger.warning(f"Failed to end OCR error span: {span_err}")
            raise Exception(f"Parallel OCR processing error: {str(e)}") from e


# Singleton instance
ocr_service = OCRService()
