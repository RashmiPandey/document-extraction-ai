"""Color utilities for highlighting"""
from typing import Tuple, Optional


def hex_to_rgba_tuple(hex_color: str, opacity: float = 0.4) -> Optional[Tuple[float, float, float, float]]:
    """Convert a hex color string to an RGBA tuple with values between 0 and 1."""
    if not hex_color or not isinstance(hex_color, str):
        return None
        
    hex_color = hex_color.lstrip('#')
    if len(hex_color) == 6:
        r = int(hex_color[0:2], 16) / 255.0
        g = int(hex_color[2:4], 16) / 255.0
        b = int(hex_color[4:6], 16) / 255.0
        return (r, g, b, opacity)
    return None
