"""Validation utilities"""
import re
from typing import List, Tuple


class PasswordValidator:
    """Password validation utility"""
    
    COMMON_WEAK = [
        'password', '123456', '123456789', 'qwerty', 'admin', 
        'letmein', 'welcome', '12345678'
    ]
    
    @staticmethod
    def validate(password: str) -> Tuple[bool, List[str]]:
        """
        Validate password complexity.
        
        Args:
            password: Password to validate
            
        Returns:
            Tuple of (is_valid, error_messages)
        """
        errors = []
        
        if not re.search(r'[a-z]', password):
            errors.append("at least one lowercase letter")
        if not re.search(r'[A-Z]', password):
            errors.append("at least one uppercase letter")
        if not re.search(r'\d', password):
            errors.append("at least one number")
        if not re.search(r'[@$!%*?&]', password):
            errors.append("at least one special character (@$!%*?&)")
        if password.lower() in PasswordValidator.COMMON_WEAK:
            errors.append("not be a commonly used weak password")
        
        return (len(errors) == 0, errors)
