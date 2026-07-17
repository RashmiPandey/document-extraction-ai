"""File utility functions"""
import os
import uuid
from datetime import datetime
from typing import Tuple


def generate_secure_filename() -> str:
    """Generate a secure UUID-based filename"""
    return str(uuid.uuid4())


def get_file_extension(filename: str) -> str:
    """Get file extension from filename"""
    return os.path.splitext(filename)[1].lower()


def is_allowed_file_type(filename: str, allowed_extensions: list) -> bool:
    """Check if file type is allowed"""
    ext = get_file_extension(filename)
    return ext in allowed_extensions


def get_date_based_path(base_path: str = "documents") -> str:
    """
    Get date-based file storage path
    
    Args:
        base_path: Base storage directory
        
    Returns:
        Path with date subfolder (e.g., documents/2025-12-23)
    """
    current_date = datetime.now().strftime("%Y-%m-%d")
    return os.path.join(base_path, current_date)


def ensure_directory_exists(directory: str) -> None:
    """Create directory if it doesn't exist"""
    os.makedirs(directory, exist_ok=True)


def get_file_size_mb(size_bytes: int) -> float:
    """Convert bytes to megabytes"""
    return size_bytes / (1024 * 1024)
