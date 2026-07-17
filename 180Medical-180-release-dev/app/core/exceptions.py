"""Custom exception classes for the application"""
from typing import Any, Optional


class AppException(Exception):
    """Base exception for all application exceptions"""
    
    def __init__(
        self,
        message: str,
        status_code: int = 500,
        details: Optional[dict] = None
    ):
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)


class AuthenticationError(AppException):
    """Raised when authentication fails"""
    
    def __init__(self, message: str = "Authentication failed", details: Optional[dict] = None):
        super().__init__(message, status_code=401, details=details)


class AuthorizationError(AppException):
    """Raised when user lacks required permissions"""
    
    def __init__(self, message: str = "Insufficient permissions", details: Optional[dict] = None):
        super().__init__(message, status_code=403, details=details)


class NotFoundError(AppException):
    """Raised when a resource is not found"""
    
    def __init__(self, message: str = "Resource not found", details: Optional[dict] = None):
        super().__init__(message, status_code=404, details=details)


class ValidationError(AppException):
    """Raised when validation fails"""
    
    def __init__(self, message: str = "Validation failed", details: Optional[dict] = None):
        super().__init__(message, status_code=422, details=details)


class ProcessingError(AppException):
    """Raised when file processing fails"""
    
    def __init__(self, message: str = "Processing failed", details: Optional[dict] = None):
        super().__init__(message, status_code=500, details=details)


class AgentError(AppException):
    """Raised when an agent encounters an error"""
    
    def __init__(self, agent_name: str, message: str, details: Optional[dict] = None):
        super().__init__(
            message=f"Agent '{agent_name}' error: {message}",
            status_code=500,
            details=details
        )


class StorageError(AppException):
    """Raised when file storage operation fails"""
    
    def __init__(self, message: str = "Storage operation failed", details: Optional[dict] = None):
        super().__init__(message, status_code=500, details=details)


class VectorDBError(AppException):
    """Raised when vector database operation fails"""
    
    def __init__(self, message: str = "Vector DB operation failed", details: Optional[dict] = None):
        super().__init__(message, status_code=500, details=details)
