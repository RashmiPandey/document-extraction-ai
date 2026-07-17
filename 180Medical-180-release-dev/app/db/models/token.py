"""Password reset token model"""
from sqlalchemy import Column, Integer, String, DateTime, func, ForeignKey

from app.db.session import Base


class PasswordResetToken(Base):
    """Password reset token model"""
    
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String(255), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<PasswordResetToken(id={self.id}, user_id={self.user_id}, used={'Yes' if self.used_at else 'No'})>"
