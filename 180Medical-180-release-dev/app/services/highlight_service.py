"""
PDF Highlighting Service - Using pypdf (MIT License)
Highlights extracted data in scanned PDFs using OCR coordinates and fuzzy matching
"""
import os
import re
import hashlib
import logging
import colorsys
from typing import Dict, List, Tuple, Any, Optional
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject, ArrayObject, FloatObject, NameObject, DictionaryObject
from rapidfuzz import fuzz
from app.utils.color_utils import hex_to_rgba_tuple
from app.utils.text_utils import normalize_text_for_matching

logger = logging.getLogger(__name__)


class HighlightService:
    """Service for highlighting extracted data in PDFs using pypdf (MIT license)"""

    # Configuration Constants
    MIN_SIMILARITY = 85
    CONTEXT_SIMILARITY_BOOST = 10
    TIGHT_BBOX_THRESHOLD = 90
    PHRASE_MATCH_THRESHOLD = 85
    PARTIAL_MATCH_THRESHOLD = 90
    WORD_MATCH_THRESHOLD = 95
    CONTEXT_MATCH_THRESHOLD = 80
    MIN_PHRASE_LENGTH = 8
    
    def __init__(self):
        """Initialize highlighting service"""
        self.min_similarity = self.MIN_SIMILARITY  # Fuzzy match threshold (per architecture)
        self.min_word_length = 1  # Minimum word length
        self.stop_words = set()  # No stop words - all words matter in medical context
        
        logger.info("Highlight service initialized (using pypdf - MIT license)")
    
    def generate_color_for_field(self, field_name: str, opacity: float = 0.25) -> Tuple[float, float, float, float]:
        """
        Dynamically generate unique color for any field name
        """
        # Predefined colors for medical fields (normalized to lowercase)
        # RGB values (0.0-1.0), opacity 25% for visible but readable highlighting
        predefined_colors = {
            'diagnosis': (0.0, 0.0, 1.0, 0.25),                        # Blue
            'frequency': (0.0, 0.8, 1.0, 0.25),                        # Cyan
            'frequency of catheterization': (0.0, 0.8, 1.0, 0.25),     # Cyan (same as Frequency)
            'permanency': (1.0, 0.0, 1.0, 0.25),                       # Magenta/Pink
            'catheter type': (0.0, 0.8, 0.0, 0.25),                    # Green
            'coude justification': (1.0, 1.0, 0.0, 0.25),              # Yellow
            'follow-up': (1.0, 0.5, 0.0, 0.25),                        # Orange
        }
        
        # Normalize incoming field name
        field_lower = field_name.lower().strip()
        field_slug = field_lower.replace('_', ' ')
        
        # 1. Check exact or slug match in predefined (case-insensitive)
        if field_lower in predefined_colors:
            logger.info(f"  Color match (exact): '{field_name}' -> using predefined")
            return predefined_colors[field_lower]
            
        if field_slug in predefined_colors:
            logger.info(f"  Color match (slug): '{field_name}' -> using predefined")
            return predefined_colors[field_slug]
            
        # 2. Fallback to dynamic generation
        hash_val = int(hashlib.md5(field_name.encode()).hexdigest()[:8], 16)
        hue = (hash_val % 360) / 360.0
        
        # HSV to RGB conversion - using lower saturation and higher value for pastel feel
        saturation, value = 0.4, 0.95
        r, g, b = colorsys.hsv_to_rgb(hue, saturation, value)
        
        logger.info(f"  Color match (dynamic): '{field_name}' -> using hash-based color")
        return (r, g, b, 0.25)  # 25% opacity
    
    def group_words_into_lines(self, ocr_results: List[Dict]) -> Dict[int, List[Dict]]:
        """
        Group OCR words into lines based on Y-coordinates.
        
        Returns:
            Dict mapping page_number to list of lines, where each line is a Dict with:
            - words: List of word objects in line
            - bbox: Full bounding box of the line
            - text: Consolidated text of the line
        """
        page_lines = {}
        
        for page_ocr in ocr_results:
            page_num = page_ocr['page_number']
            words = sorted(page_ocr.get('words', []), key=lambda w: (w['bbox']['y'], w['bbox']['x']))
            
            lines = []
            if not words:
                page_lines[page_num] = []
                continue
                
            current_line_words = [words[0]]
            
            for i in range(1, len(words)):
                prev_word = words[i-1]
                curr_word = words[i]
                
                # Check if word is on same line
                # Vertical overlap check: significant overlap in Y center
                prev_y_center = prev_word['bbox']['y'] + (prev_word['bbox']['height'] / 2)
                curr_y_center = curr_word['bbox']['y'] + (curr_word['bbox']['height'] / 2)
                y_diff = abs(prev_y_center - curr_y_center)
                
                # Thresholds for line grouping
                y_threshold = (prev_word['bbox']['height'] + curr_word['bbox']['height']) / 4
                
                # NEW: Horizontal gap check. If words are too far apart (e.g. > 100 pixels),
                # they might be different columns/regions, even if on the same Y.
                # However, for highlighting, we usually want to follow the OCR's lead.
                # We'll stick to Y-based grouping but implement tighter bboxes during matching.
                
                if y_diff < y_threshold:
                    current_line_words.append(curr_word)
                else:
                    # Finalize current line
                    lines.append(self._create_line_object(current_line_words))
                    current_line_words = [curr_word]
            
            # Add last line
            if current_line_words:
                lines.append(self._create_line_object(current_line_words))
                
            # NEW: Attach line bbox to each word in the original ocr_results
            # This allows find_fuzzy_matches to return the line bbox for highlighting
            for line in lines:
                for word in line['words']:
                    word['line_bbox'] = line['bbox']
                
            page_lines[page_num] = lines
            
        return page_lines

    def _create_line_object(self, words: List[Dict]) -> Dict:
        """Helper to create a consolidated line object from words"""
        if not words: return {}
        
        # Sort words by X for correct text order
        sorted_words = sorted(words, key=lambda w: w['bbox']['x'])
        
        min_x = min(w['bbox']['x'] for w in words)
        min_y = min(w['bbox']['y'] for w in words)
        max_x_end = max(w['bbox']['x'] + w['bbox']['width'] for w in words)
        max_y_end = max(w['bbox']['y'] + w['bbox']['height'] for w in words)
        
        return {
            'words': sorted_words,
            'bbox': {
                'x': min_x,
                'y': min_y,
                'width': max_x_end - min_x,
                'height': max_y_end - min_y
            },
            'text': " ".join(w['text'] for w in sorted_words)
        }

    def _flatten_nested_values(self, data: Any) -> List[str]:
        """Recursively collect all leaf values from any structure (dict, list, etc)"""
        values = []
        if isinstance(data, dict):
            for v in data.values():
                values.extend(self._flatten_nested_values(v))
        elif isinstance(data, list):
            for v in data:
                values.extend(self._flatten_nested_values(v))
        elif data is not None:
            s_val = str(data).strip()
            # Note: field_name context added in the calling loop to filter smarter
            if len(s_val) >= 2:
                values.append(s_val)
        return list(set(values)) # Unique values only

    def is_noise_value(self, value: str, field_name: str = None) -> bool:
        """Check if a string is too generic to highlight safely"""
        val_lower = value.lower().strip().strip(':')
        
        # 1. Block exact field name matches (prevents highlighting headers)
        if field_name:
            fn_lower = field_name.lower().strip()
            if val_lower == fn_lower:
                return True
                
        # 2. Comprehensive administrative noise list
        # These are tokens or phrases that should almost never be highlighted as "data"
        noise_phrases = {
            'null', 'none', 'unknown', 'n/a', 'not specified', 'unknown value',
            'page', 'of', 'date', 'time', 'patient', 'medical', 'record', 'confidential',
            'signature', 'assessment', 'plan', 'history', 'physical', 'report', 'results',
            'information', 'summary', 'details', 'notes', 'comment', 'description',
            'medical necessity', 'order date', 'service date', 'provider name'
        }
        
        if val_lower in noise_phrases:
            return True
            
        # 3. Block standalone page numbers or short numeric noise
        if re.match(r'^(page\s+)?\d{1,2}$', val_lower):
            return True
            
        # 4. Strict words that represent headers usually
        header_words = {'diagnosis', 'record', 'justification', 'permanency', 'patient'}
        if val_lower in header_words:
            return True

        # 5. Very common status values that cause "highlight splatter" if not specific
        # Only treat as noise if they are the ENTIRE value
        common_status = {'yes', 'no', 'prescribed', 'failed', 'not prescribed', 'not specified', 'na', 'n/a', 'none'}
        if val_lower in common_status:
            return True

        return False

    def validate_bbox(self, bbox: Dict, image_dims: Dict) -> bool:
        """
        Comprehensive validation for bounding box coordinates:
        1. Not empty or zero area
        2. Within image bounds
        3. Reasonable dimensions (filtered noise specks)
        4. Reasonable aspect ratio (filtered lines/borders)
        """
        if not bbox or not image_dims:
            return False
            
        x, y = bbox.get('x', 0), bbox.get('y', 0)
        w, h = bbox.get('width', 0), bbox.get('height', 0)
        img_w, img_h = image_dims.get('width', 0), image_dims.get('height', 0)
        
        # 1. Existence Check
        if w <= 0 or h <= 0:
            return False
            
        # 2. Speck/Noise Filtering (Strict)
        # At 300 DPI, a single character is typically 15-30 pixels tall.
        # Anything smaller than 5x8 is almost certainly noise or a stray dot.
        if w < 4 or h < 6:
            # logger.debug(f"Rejecting speck: {w}x{h}")
            return False
            
        # 3. Bounds check - Must be within original image space
        # We allow a tiny margin for OCR overflow, but nothing drastic
        if x < -10 or y < -10: return False
        if x > img_w or y > img_h: return False
        
        # 4. Aspect Ratio & Line Filtering
        # Text characters/lines have limited height vs width.
        # Extreme vertical lines (aspect ratio > 4) are usually table borders or noise.
        if h > w * 5 and h > 50:
            logger.warning(f"Rejecting extreme vertical line: {w}x{h}")
            return False
            
        # 5. Page-spanning "Splatter" Protection
        # A single highlight shouldn't span more than 98% of the page
        if w > (img_w * 0.98) or h > (img_h * 0.98):
            logger.warning(f"Rejecting page-spanning box: {w}x{h}")
            return False
            
        return True

    def normalize_text(self, text: str) -> str:
        """
        Normalize text for robust matching.
        Delegates to shared utility used by all highlight services to keep
        matching behavior consistent across OCR providers.
        """
        return normalize_text_for_matching(text)

    def _get_tight_bbox_for_matches(self, words: List[Dict], evidence_text: str) -> Optional[Dict]:
        """
        Finds the subset of words in a line that most closely matches the evidence_text
        and returns a bounding box for just those words.
        """
        if not words or not evidence_text: return None
        
        normalized_evidence = self.normalize_text(evidence_text)
        
        best_bbox = None
        max_sim = 0
        
        # Sliding window over words in the line
        for start in range(len(words)):
            for end in range(start + 1, len(words) + 1):
                window = words[start:end]
                window_text = " ".join(w['text'] for w in window)
                norm_window = self.normalize_text(window_text)
                
                sim = fuzz.ratio(normalized_evidence, norm_window)
                if sim > max_sim:
                    max_sim = sim
                    # Create bbox for window
                    min_x = min(w['bbox']['x'] for w in window)
                    min_y = min(w['bbox']['y'] for w in window)
                    max_x = max(w['bbox']['x'] + w['bbox']['width'] for w in window)
                    max_y = max(w['bbox']['y'] + w['bbox']['height'] for w in window)
                    best_bbox = {
                        'x': min_x, 'y': min_y,
                        'width': max_x - min_x, 'height': max_y - min_y
                    }
        
        # If we found a very good match (90%+), use the window bbox
        if max_sim >= self.TIGHT_BBOX_THRESHOLD:
            return best_bbox
            
        # Fallback: if no good window found, use the first/last word's bounds if partial is okay
        # (Though usually we want the whole line if the alignment is unclear)
        return None

    def find_evidence_matches(
        self,
        evidence_text: str,
        ocr_results: List[Dict],
        field_name: str = None,
        context_section: str = None,
        page_number: int = None,
        page_lines: Dict[int, List[Dict]] = None,
        current_pages: List[int] = None,
        strict_page_only: bool = False
    ) -> List[Dict]:
        """
        Specialized matching for evidence text (sentences/phrases)
        1. Normalize inputs
        2. Higher threshold
        3. Context validation
        4. Focus on specific page if provided, fallback to current_pages only
        5. Multi-line matching: combine 2-3 adjacent lines for evidence spanning line breaks
        """
        if not evidence_text: return []
        
        matches = []
        normalized_evidence = self.normalize_text(evidence_text)
        if not normalized_evidence: return []

        if not page_lines:
            page_lines = self.group_words_into_lines(ocr_results)

        # Build page dimensions map
        page_dims_map = {res['page_number']: res['image_dimensions'] for res in ocr_results if 'image_dimensions' in res}

        # Step 1: Try searching the suggested page first
        search_pages = []
        if page_number and page_number in page_lines:
            search_pages = [page_number]
            logger.info(f"  Searching suggested page {page_number} for evidence...")
        else:
            search_pages = sorted(page_lines.keys())
            logger.info(f"  Searching all pages for evidence...")

        matched_bboxes = set()

        def _merge_bboxes(bbox1: Dict, bbox2: Dict) -> Dict:
            """Merge two bounding boxes into one that covers both."""
            x1 = min(bbox1['x'], bbox2['x'])
            y1 = min(bbox1['y'], bbox2['y'])
            x2 = max(bbox1['x'] + bbox1['width'], bbox2['x'] + bbox2['width'])
            y2 = max(bbox1['y'] + bbox1['height'], bbox2['y'] + bbox2['height'])
            return {'x': x1, 'y': y1, 'width': x2 - x1, 'height': y2 - y1}

        def _search_in_pages(target_pages):
            found_matches = []
            for p_num in target_pages:
                lines = page_lines.get(p_num, [])
                
                # Single-line matching
                for line in lines:
                    normalized_line = self.normalize_text(line['text'])
                    if not normalized_line: continue
                    
                    similarity = fuzz.partial_ratio(normalized_evidence, normalized_line)
                    
                    # Context Boosts
                    if context_section:
                        norm_context = self.normalize_text(context_section)
                        if norm_context and norm_context in normalized_line:
                            similarity = min(100, similarity + self.CONTEXT_SIMILARITY_BOOST)
                    
                    if field_name:
                        norm_field = self.normalize_text(field_name)
                        if norm_field and norm_field in normalized_line:
                            similarity = min(100, similarity + self.CONTEXT_SIMILARITY_BOOST)

                    if similarity >= self.PARTIAL_MATCH_THRESHOLD:
                        tight_bbox = self._get_tight_bbox_for_matches(line['words'], evidence_text)
                        bbox = tight_bbox if tight_bbox else line['bbox']
                        
                        if not self.validate_bbox(bbox, page_dims_map.get(p_num, {})):
                            logger.warning(f"  [HIGHLIGHT] Bbox validation failed for single-line match on page {p_num}: {bbox}")
                            continue

                        bbox_key = (p_num, bbox['x'], bbox['y'], bbox['width'], bbox['height'])
                        
                        if bbox_key not in matched_bboxes:
                            found_matches.append({
                                'page_number': p_num,
                                'bbox': bbox,
                                'line_bbox': line['bbox'],
                                'image_dimensions': page_dims_map.get(p_num, {}),
                                'word': line['text'],
                                'matched_token': evidence_text, 
                                'similarity': similarity
                            })
                            matched_bboxes.add(bbox_key)
                
                # Multi-line matching: combine 2-3 adjacent lines
                if not found_matches:
                    for i in range(len(lines) - 1):
                        # Try 2-line combination
                        combined_2 = lines[i]['text'] + " " + lines[i+1]['text']
                        normalized_combined = self.normalize_text(combined_2)
                        similarity = fuzz.partial_ratio(normalized_evidence, normalized_combined)
                        
                        if similarity >= self.PARTIAL_MATCH_THRESHOLD:
                            merged_bbox = _merge_bboxes(lines[i]['bbox'], lines[i+1]['bbox'])
                            if not self.validate_bbox(merged_bbox, page_dims_map.get(p_num, {})):
                                logger.warning(f"  [HIGHLIGHT] Bbox validation failed for multi-line match on page {p_num}: {merged_bbox}")
                                continue
                            
                            bbox_key = (p_num, merged_bbox['x'], merged_bbox['y'], merged_bbox['width'], merged_bbox['height'])
                            if bbox_key not in matched_bboxes:
                                found_matches.append({
                                    'page_number': p_num,
                                    'bbox': merged_bbox,
                                    'line_bbox': merged_bbox,
                                    'image_dimensions': page_dims_map.get(p_num, {}),
                                    'word': combined_2,
                                    'matched_token': evidence_text,
                                    'similarity': similarity
                                })
                                matched_bboxes.add(bbox_key)
                                logger.info(f"  [HIGHLIGHT] Multi-line match (2 lines) on page {p_num}, similarity: {similarity}")
                                break  # Found a match, stop combining
                        
                        # Try 3-line combination if 2-line did not match
                        if i + 2 < len(lines):
                            combined_3 = combined_2 + " " + lines[i+2]['text']
                            normalized_combined_3 = self.normalize_text(combined_3)
                            similarity_3 = fuzz.partial_ratio(normalized_evidence, normalized_combined_3)
                            
                            if similarity_3 >= self.PARTIAL_MATCH_THRESHOLD:
                                merged_bbox_3 = _merge_bboxes(_merge_bboxes(lines[i]['bbox'], lines[i+1]['bbox']), lines[i+2]['bbox'])
                                if not self.validate_bbox(merged_bbox_3, page_dims_map.get(p_num, {})):
                                    continue
                                
                                bbox_key = (p_num, merged_bbox_3['x'], merged_bbox_3['y'], merged_bbox_3['width'], merged_bbox_3['height'])
                                if bbox_key not in matched_bboxes:
                                    found_matches.append({
                                        'page_number': p_num,
                                        'bbox': merged_bbox_3,
                                        'line_bbox': merged_bbox_3,
                                        'image_dimensions': page_dims_map.get(p_num, {}),
                                        'word': combined_3,
                                        'matched_token': evidence_text,
                                        'similarity': similarity_3
                                    })
                                    matched_bboxes.add(bbox_key)
                                    logger.info(f"  [HIGHLIGHT] Multi-line match (3 lines) on page {p_num}, similarity: {similarity_3}")
                                    break

            return found_matches

        matches = _search_in_pages(search_pages)

        if not matches and page_number:
            logger.info(f"  [HIGHLIGHT] No match found on page {page_number} for evidence — no cross-page fallback")
        
        if matches:
            logger.info(f"  [HIGHLIGHT] Found {len(matches)} evidence matches (avg similarity: {sum(m['similarity'] for m in matches)/len(matches):.1f}%)")
        else:
            logger.info(f"  [HIGHLIGHT] No evidence matches found for field: '{field_name or 'unknown'}'")

        return matches

    def find_fuzzy_matches(
        self, 
        extracted_value: str, 
        ocr_results: List[Dict],
        field_name: str = None,
        page_lines: Dict[int, List[Dict]] = None
    ) -> List[Dict]:
        """
        Find OCR words/lines that match the extracted value using fuzzy matching
        """
        if not extracted_value:
            return []
            
        # Recursive handling for complex types
        if isinstance(extracted_value, (list, dict)):
            all_matches = []
            for item in self._flatten_nested_values(extracted_value):
                all_matches.extend(self.find_fuzzy_matches(item, ocr_results, field_name, page_lines))
            return all_matches
        
        val_str = str(extracted_value).lower().strip()
        
        # 1. Conservative Label Stripping
        if field_name:
            fn_lower = field_name.lower().strip()
            label_patterns = [
                rf"^{re.escape(fn_lower)}\s*[:\-]",
                rf"^{re.escape(fn_lower.replace('_', ' '))}\s*[:\-]",
            ]
            for pattern in label_patterns:
                if re.search(pattern, val_str):
                    val_str = re.sub(pattern, '', val_str).strip()
                    break

        if len(val_str) < 1:
            return []
            
        if self.is_noise_value(val_str, field_name):
            return []
        
        matches = []
        matched_bboxes = set()
        
        # Build page dimensions map
        page_dims_map = {res['page_number']: res['image_dimensions'] for res in ocr_results if 'image_dimensions' in res}

        # 2. PHRASE/KEYWORD MATCHING
        if page_lines:
            for page_num, lines in page_lines.items():
                for line in lines:
                    line_text = line['text'].lower()
                    is_phrase = ' ' in val_str
                    
                    # A. PHRASE MATCHING (Uses Line BBox)
                    if is_phrase or len(val_str) > self.MIN_PHRASE_LENGTH:
                        similarity = fuzz.partial_ratio(val_str, line_text)
                        threshold = self.PHRASE_MATCH_THRESHOLD if is_phrase else self.PARTIAL_MATCH_THRESHOLD
                        
                        if similarity >= threshold:
                            # Context Boost
                            if field_name and fuzz.partial_ratio(field_name.lower(), line_text) > self.CONTEXT_MATCH_THRESHOLD:
                                similarity = min(100, similarity + self.CONTEXT_SIMILARITY_BOOST)

                            bbox = line['bbox']
                            if not self.validate_bbox(bbox, page_dims_map.get(page_num, {})):
                                continue

                            bbox_key = (page_num, bbox['x'], bbox['y'], bbox['width'], bbox['height'])
                            if bbox_key not in matched_bboxes:
                                matches.append({
                                    'page_number': page_num,
                                    'bbox': bbox,
                                    'line_bbox': bbox,
                                    'image_dimensions': page_dims_map.get(page_num, {}),
                                    'word': line['text'],
                                    'matched_token': val_str,
                                    'similarity': similarity
                                })
                                matched_bboxes.add(bbox_key)
                    
                    # B. SINGLE WORD MATCHING (Uses Word Bbox - High Precision)
                    else:
                        for word_data in line['words']:
                            word_text = word_data['text'].lower().strip('.,;:!?()/-')
                            if not word_text or len(word_text) < 2: continue
                            
                            similarity = fuzz.ratio(val_str, word_text)
                            if similarity >= self.WORD_MATCH_THRESHOLD:
                                bbox = word_data['bbox']
                                if not self.validate_bbox(bbox, page_dims_map.get(page_num, {})):
                                    continue
                                    
                                bbox_key = (page_num, bbox['x'], bbox['y'], bbox['width'], bbox['height'])
                                if bbox_key not in matched_bboxes:
                                    matches.append({
                                        'page_number': page_num,
                                        'bbox': bbox,
                                        'line_bbox': word_data.get('line_bbox', bbox),
                                        'image_dimensions': page_dims_map.get(page_num, {}),
                                        'word': word_data['text'],
                                        'matched_token': val_str,
                                        'similarity': similarity
                                    })
                                    matched_bboxes.add(bbox_key)

        # 3. TOKEN FALLBACK (For split words or imperfect OCR)
        # ONLY if no matches found
        if not matches:
            clean_value = val_str.replace(',', ' ').replace('.', ' ').replace(':', ' ').replace('/', ' ').replace('-', ' ')
            value_tokens = [t for t in clean_value.split() if len(t) >= 4 or t.isdigit()]
            
            if value_tokens:
                for page_ocr in ocr_results:
                    page_num = page_ocr['page_number']
                    for word_data in page_ocr['words']:
                        word_text = word_data['text'].lower().strip('.,;:!?()/-')
                        if len(word_text) < 3: continue
                        for token in value_tokens:
                            if fuzz.ratio(word_text, token) >= self.WORD_MATCH_THRESHOLD:
                                bbox = word_data['bbox']
                                
                                # VALIDATE BBOX before adding match
                                if not self.validate_bbox(bbox, page_ocr['image_dimensions']):
                                    continue
                                    
                                line_bbox = word_data.get('line_bbox')
                                bbox_key = (page_num, bbox['x'], bbox['y'], bbox['width'], bbox['height'])
                                if bbox_key not in matched_bboxes:
                                    matches.append({
                                        'page_number': page_num,
                                        'bbox': bbox,
                                        'line_bbox': line_bbox,
                                        'image_dimensions': page_ocr['image_dimensions'],
                                        'word': word_data['text'],
                                        'matched_token': token,
                                        'similarity': fuzz.ratio(word_text, token)
                                    })
                                    matched_bboxes.add(bbox_key)
                                break
        return matches
    
    def convert_image_coords_to_pdf(
        self,
        bbox: Dict,
        crop_left: float,
        crop_bottom: float,
        crop_width: float,
        crop_height: float,
        image_dims: Dict,
        rotation: int = 0
    ) -> RectangleObject:
        """
        Convert image pixel coordinates to PDF coordinates, accounting for
        CropBox offset and rotation.

        pdf2image renders the CropBox area, so scaling must use CropBox
        dimensions, and the CropBox origin offset must be added since PDF
        annotations live in MediaBox coordinate space.

        Args:
            bbox: Bounding box in pixels {x, y, width, height}
            crop_left: CropBox left edge in PDF points
            crop_bottom: CropBox bottom edge in PDF points
            crop_width: CropBox width in PDF points
            crop_height: CropBox height in PDF points
            image_dims: Original image dimensions {width, height}
            rotation: Page rotation in degrees (0, 90, 180, 270)

        Returns:
            RectangleObject in PDF coordinate system (MediaBox space)
        """
        # Scale from image pixels to CropBox points
        scale_x = crop_width / image_dims['width']
        scale_y = crop_height / image_dims['height']

        # Initial points in visual space (top-left origin)
        vx0, vy0 = bbox['x'], bbox['y']
        vx1, vy1 = bbox['x'] + bbox['width'], bbox['y'] + bbox['height']

        # CropBox top in MediaBox coordinates
        crop_top = crop_bottom + crop_height

        if rotation == 0:
            x0 = crop_left + vx0 * scale_x
            y0 = crop_top - vy0 * scale_y
            x1 = crop_left + vx1 * scale_x
            y1 = crop_top - vy1 * scale_y
        elif rotation == 180:
            x0 = crop_left + crop_width - vx0 * scale_x
            y0 = crop_bottom + vy0 * scale_y
            x1 = crop_left + crop_width - vx1 * scale_x
            y1 = crop_bottom + vy1 * scale_y
        elif rotation == 90:
            x0 = crop_left + vy0 * scale_y
            y0 = crop_bottom + vx0 * scale_x
            x1 = crop_left + vy1 * scale_y
            y1 = crop_bottom + vx1 * scale_x
        elif rotation == 270:
            x0 = crop_left + crop_width - vy0 * scale_y
            y0 = crop_top - vx0 * scale_x
            x1 = crop_left + crop_width - vy1 * scale_y
            y1 = crop_top - vx1 * scale_x
        else:
            x0 = crop_left + vx0 * scale_x
            y0 = crop_top - vy0 * scale_y
            x1 = crop_left + vx1 * scale_x
            y1 = crop_top - vy1 * scale_y

        # RectangleObject needs [min_x, min_y, max_x, max_y]
        return RectangleObject([
            min(x0, x1), min(y0, y1),
            max(x0, x1), max(y0, y1)
        ])
    
    def create_highlight_annotation(
        self,
        rect: RectangleObject,
        color: Tuple[float, float, float, float]
    ) -> DictionaryObject:
        """
        Create a highlight annotation for pypdf
        
        Args:
            rect: Rectangle coordinates
            color: RGBA color tuple
            
        Returns:
            Annotation dictionary object
        """
        annotation = DictionaryObject()
        annotation.update({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Highlight"),
            NameObject("/Rect"): rect,
            NameObject("/C"): ArrayObject([FloatObject(color[0]), FloatObject(color[1]), FloatObject(color[2])]),
            NameObject("/CA"): FloatObject(color[3]),  # Constant Alpha (Opacity)
            NameObject("/BM"): NameObject("/Multiply"), # Blend Mode: Multiply for better text visibility
            NameObject("/QuadPoints"): ArrayObject([
                FloatObject(rect[0]), FloatObject(rect[3]),
                FloatObject(rect[2]), FloatObject(rect[3]),
                FloatObject(rect[0]), FloatObject(rect[1]),
                FloatObject(rect[2]), FloatObject(rect[1])
            ]),
        })
        return annotation
    
    def highlight_document(
        self, 
        pdf_path: str, 
        extracted_data: Dict, 
        ocr_results: List[Dict],
        output_path: str,
        source_notes: Dict[str, str] = None,
        field_coordinates: Dict[str, Any] = None,
        current_pages: List[int] = None,
        strict_page_only: bool = False,
        category_colors: Dict[str, str] = None
    ) -> str:
        """
        Main highlighting function - highlights extracted data in PDF
        
        Args:
            pdf_path: Path to original PDF
            extracted_data: Dictionary of extracted field values
            ocr_results: OCR data with word coordinates
            output_path: Where to save highlighted PDF
            source_notes: Dictionary mapping field names to source pages
            field_coordinates: Optional pre-extracted coordinates from LLM/Extraction agent
            
        Returns:
            Path to highlighted PDF
            
        Raises:
            FileNotFoundError: If PDF doesn't exist
            Exception: For PDF processing errors
        """
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF not found: {pdf_path}")
        
        source_notes = source_notes or {}
        field_coordinates = field_coordinates or {}
        
        logger.info("=" * 80)
        logger.info("HIGHLIGHT SERVICE: Starting document highlighting")
        logger.info("=" * 80)
        logger.info(f"PDF Path: {pdf_path}")
        logger.info(f"Number of fields to highlight: {len(extracted_data)}")
        logger.info(f"OCR Results Pages: {len(ocr_results)}")
        logger.info(f"Pre-extracted coordinates available: {len(field_coordinates)} categories")
        if current_pages:
            logger.info(f"Current pages filter: {current_pages}")
        
        for i, ocr_page in enumerate(ocr_results):
            word_count = len(ocr_page.get('words', []))
            if word_count == 0 and ocr_page.get('text', '').strip():
                logger.warning(f"  [HIGHLIGHT] Page {i+1}: has text but 0 word coordinates - highlighting may be incomplete")
            else:
                logger.info(f"  Page {i+1}: {word_count} words")
        
        
        logger.info(f"Starting PDF highlighting for: {pdf_path}")
        
        try:
            # Open PDF
            reader = PdfReader(pdf_path)
            writer = PdfWriter()
            
            total_highlights = 0
            field_stats = {}
            coordinates_collected = {}  # Collect PDF-space bboxes for output JSON
            colors_collected = {}  # Collect highlight color per category for frontend
            
            # First, copy all pages
            for page in reader.pages:
                writer.add_page(page)
            
            # NEW: Pre-group words into lines for full-line highlighting
            page_lines_map = self.group_words_into_lines(ocr_results)
            
            # Build a map of page number to image dimensions for quick lookup
            page_dims_map = {
                res['page_number']: res['image_dimensions'] 
                for res in ocr_results 
                if 'image_dimensions' in res
            }
            
            # Process each field
            for field_name, field_value in extracted_data.items():
                if not field_value:
                    continue
                
                # Handle nested structure (Checklist/Template format)
                # Example: "Diagnosis": {"parameters": [{"name": "Clinical Condition", "value": "..."}]}
                items_to_process = []
                
                if isinstance(field_value, dict) and "parameters" in field_value:
                    # Nested format (v2.0/v2.1 style)
                    for param in field_value["parameters"]:
                        if param.get("isActive", True) and param.get("value"):
                            items_to_process.append({
                                "name": param["name"],  # Use parameter name for source lookup
                                "value": param["value"]
                            })
                elif isinstance(field_value, list):
                    # List format - could be v2.2 category arrays or v2.0 parameter lists
                    for item in field_value:
                        if isinstance(item, dict) and "name" in item and "value" in item:
                            # v2.0 style: list of parameter objects
                            items_to_process.append(item)
                        elif isinstance(item, str):
                            # v2.2 style: simple string array (e.g., Diagnosis: ["value1", "value2"])
                            items_to_process.append({
                                "name": field_name,  # Use category name
                                "value": item  # Each array element as separate value
                            })
                        # Ignore other types (None, numbers, etc.)

                else:
                    # Flat format
                    items_to_process.append({
                        "name": field_name,
                        "value": field_value
                    })

                total_field_matches = 0
                # Track which categories already had v2.5 evidence processed
                # to avoid duplicate highlighting when a category has list values
                evidence_processed_categories = set()
                
                for item in items_to_process:
                    param_name = item["name"]
                    param_value = item["value"]
                    
                    if not param_value:
                        continue

                    logger.info(f"Processing field: {param_name}")
                    
                    # Reset allowed pages for each parameter
                    allowed_pages = set()
                    
                    # NEW: Check if we have pre-extracted coordinates for this field/category
                    matches = []
                    
                    # Try to find pre-extracted coordinates in field_coordinates
                    # It can be keyed by category (field_name) or parameter name
                    pre_extracted = field_coordinates.get(field_name) or field_coordinates.get(param_name)
                    
                    if pre_extracted and isinstance(pre_extracted, dict) and "coordinates" in pre_extracted:
                        coord_list = pre_extracted.get("coordinates", [])
                        if coord_list:
                            logger.info(f"  Using {len(coord_list)} pre-extracted coordinates for '{param_name}'")
                            for c in coord_list:
                                page_num = c.get('page')
                                matches.append({
                                    'page_number': page_num,
                                    'bbox': c.get('bbox'),
                                    'line_bbox': c.get('line_bbox') or c.get('bbox'),
                                    'image_dimensions': page_dims_map.get(page_num, ocr_results[0]['image_dimensions'] if ocr_results else {}),
                                    'word': c.get('word', param_value),
                                    'matched_token': c.get('matched_token', param_value),
                                    'similarity': c.get('similarity', 100)
                                })
                    
                    if not matches:
                        # v2.5: Try evidence-based matching using field_coordinates
                        if pre_extracted and isinstance(pre_extracted, list):
                            # Skip if this category's evidence was already processed
                            # (happens when category value is a list like Diagnosis: ["v1", "v2", "v3"])
                            evidence_key = field_name if pre_extracted == field_coordinates.get(field_name) else param_name
                            if evidence_key in evidence_processed_categories:
                                logger.info(f"  [HIGHLIGHT] Skipping duplicate evidence processing for '{param_name}' (already processed for category '{evidence_key}')")
                                continue
                            
                            # v2.6 format: list of {evidence_text, page_number, section, value}
                            for evidence_item in pre_extracted:
                                evidence_text = evidence_item.get("evidence_text", "")
                                evidence_page = evidence_item.get("page_number")
                                evidence_section = evidence_item.get("section", "")
                                evidence_value = evidence_item.get("value", "")
                                if evidence_text:
                                    evidence_matches = self.find_evidence_matches(
                                        evidence_text=evidence_text,
                                        ocr_results=ocr_results,
                                        field_name=field_name,
                                        page_number=evidence_page,
                                        page_lines=page_lines_map,
                                        current_pages=current_pages,
                                        strict_page_only=strict_page_only
                                    )
                                    # Tag each match with evidence metadata for coordinate collection
                                    for em in evidence_matches:
                                        if isinstance(em, dict):
                                            em['evidence_text'] = evidence_text
                                            em['section'] = evidence_section
                                            em['evidence_value'] = evidence_value
                                    matches.extend(evidence_matches)
                            
                            if matches:
                                logger.info(f"  [HIGHLIGHT] v2.5 evidence matching found {len(matches)} matches for '{param_name}'")
                                using_pre_extracted = True
                                evidence_processed_categories.add(evidence_key)
                            else:
                                logger.info(f"  [HIGHLIGHT] v2.5 evidence matching found no matches for '{param_name}'")
                                using_pre_extracted = True
                        else:
                            logger.info(f"  [HIGHLIGHT] No pre-extracted coordinates for '{param_name}'")
                            using_pre_extracted = False
                    else:
                        using_pre_extracted = True
                    
                    if not matches:
                        logger.info(f"  [HIGHLIGHT] No highlighting matches found for '{param_name}'")
                        continue
                    
                    logger.info(f"  Highlighting '{param_name}' on all appearing pages ({len(matches)} highlights)")

                    total_field_matches += len(matches)

                    # Get color for this field (prefer template color)
                    hex_color = category_colors.get(field_name) if category_colors else None
                    if hex_color:
                        color = hex_to_rgba_tuple(hex_color, opacity=0.4) or self.generate_color_for_field(field_name)
                    else:
                        color = self.generate_color_for_field(field_name)
                    
                    # Store color for output JSON
                    if field_name not in colors_collected:
                        if hex_color:
                            colors_collected[field_name] = hex_color
                        else:
                            colors_collected[field_name] = f"rgba({int(color[0]*255)}, {int(color[1]*255)}, {int(color[2]*255)}, {color[3]})"
                    
                    # NEW: Line-based highlighting deduplication
                    highlighted_lines = set() # (page_num, x, y, w, h)
                    
                    for match in matches:
                        page_num = match['page_number'] - 1
                        if page_num >= len(writer.pages): continue
                        
                        page = writer.pages[page_num]
                        image_dims = match.get('image_dimensions')
                        if not image_dims or not image_dims.get('width'): continue
                        
                        # Use the specific matched bbox (now tighter) as primary, fallback to line if needed
                        bbox_to_use = match.get('bbox') or match.get('line_bbox')
                        
                        # FINAL SAFETY VALIDATION: Never highlight if bbox is empty or suspect
                        if not self.validate_bbox(bbox_to_use, image_dims):
                            logger.warning(f"  ABORTING highlight for suspect coordinates: {bbox_to_use} on page {page_num+1}")
                            continue

                        # Deduplicate
                        line_key = (page_num, bbox_to_use['x'], bbox_to_use['y'], bbox_to_use['width'], bbox_to_use['height'])
                        if line_key in highlighted_lines: continue
                        highlighted_lines.add(line_key)
                        
                        # Convert and Create — use CropBox for scaling since
                        # pdf2image renders the CropBox area, not MediaBox
                        cropbox = page.cropbox  # falls back to MediaBox if absent
                        crop_left = float(cropbox.left)
                        crop_bottom = float(cropbox.bottom)
                        crop_width = float(cropbox.width)
                        crop_height = float(cropbox.height)
                        rotation = page.get("/Rotate", 0)

                        pdf_rect = self.convert_image_coords_to_pdf(
                            bbox_to_use, crop_left, crop_bottom,
                            crop_width, crop_height, image_dims,
                            rotation=rotation
                        )
                        annotation = self.create_highlight_annotation(pdf_rect, color)
                        
                        if "/Annots" in page:
                            page["/Annots"].append(annotation)
                        else:
                            page[NameObject("/Annots")] = ArrayObject([annotation])
                        
                        total_highlights += 1
                        
                        # Collect PDF-space bbox for output JSON
                        pdf_bbox = [round(float(pdf_rect[0]), 1), round(float(pdf_rect[1]), 1),
                                    round(float(pdf_rect[2]), 1), round(float(pdf_rect[3]), 1)]
                        
                        # Filter out tiny bboxes from JSON output (PDF space: min 5pt wide, 3pt tall)
                        # This does NOT affect the PDF highlight — it's already drawn above
                        pdf_width = abs(pdf_bbox[2] - pdf_bbox[0])
                        pdf_height = abs(pdf_bbox[3] - pdf_bbox[1])
                        if pdf_width < 5.0 or pdf_height < 3.0:
                            logger.debug(f"  [COORDINATE] Skipping tiny PDF bbox for JSON: {pdf_bbox} ({pdf_width:.1f}x{pdf_height:.1f}pt)")
                            continue
                        
                        if field_name not in coordinates_collected:
                            coordinates_collected[field_name] = []
                        # Find the evidence item that produced this match
                        evidence_text = match.get('evidence_text', match.get('word', str(param_value)))
                        evidence_section = match.get('section', '')
                        coordinates_collected[field_name].append({
                            "value": match.get('evidence_value', ''),
                            "page": match['page_number'],
                            "evidence_text": evidence_text,
                            "section": evidence_section,
                            "bbox": pdf_bbox
                        })
                
                field_stats[field_name] = total_field_matches
            
            # Save highlighted PDF
            logger.info(f"Saving highlighted PDF to: {output_path}")
            with open(output_path, 'wb') as output_file:
                writer.write(output_file)
            
            # Verification Report
            logger.info("=" * 60)
            logger.info("HIGHLIGHT VERIFICATION REPORT")
            logger.info("=" * 60)
            
            evidence_tracker = {}
            if field_coordinates:
                for field, coords in field_coordinates.items():
                    if isinstance(coords, list):
                        evidence_tracker[field] = len(coords)
                    elif isinstance(coords, dict) and "coordinates" in coords:
                        evidence_tracker[field] = len(coords.get("coordinates", []))
                    else:
                        evidence_tracker[field] = 1
            
            for field_name_report in set(list(field_stats.keys()) + list(evidence_tracker.keys())):
                expected = evidence_tracker.get(field_name_report, 0)
                actual = field_stats.get(field_name_report, 0)
                
                if expected > 0 and actual >= expected:
                    status = "VERIFIED"
                elif expected > 0 and actual > 0:
                    status = f"PARTIAL - expected {expected}, got {actual}"
                elif expected > 0 and actual == 0:
                    status = f"MISSED - expected {expected} highlights"
                else:
                    status = f"{actual} highlights"
                
                logger.info(f"  {field_name_report}: {status}")
            
            total_expected = sum(evidence_tracker.values())
            logger.info(f"TOTAL: {total_expected} evidence items, {total_highlights} highlights applied")
            logger.info(f"EXTRA HIGHLIGHTS: {max(0, total_highlights - total_expected)} (from duplicate matching)")
            logger.info("=" * 60)
            
            return output_path, coordinates_collected, colors_collected
            
        except Exception as e:
            logger.error(f"[HIGHLIGHT] Failed to highlight PDF: {str(e)}")
            raise


# Singleton instance
highlight_service = HighlightService()
