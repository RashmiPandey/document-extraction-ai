"""Transaction and Transaction Block models"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, BigInteger
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.db.session import Base


class Transaction(Base):
    """Transaction information tracking"""
    __tablename__ = "transaction"

    id = Column(Integer, primary_key=True, autoincrement=True)
    transaction_id = Column(String(255), nullable=False, index=True)  # Allow duplicates
    started_at = Column(DateTime(timezone=True), nullable=False)
    total_blocks = Column(Integer, nullable=False)
    total_files = Column(Integer, nullable=False)
    session_id = Column(String(255), nullable=True)  # Langfuse session ID for flow tracking

    # Core timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # High-level status and error information for the transaction
    status = Column(String(50), nullable=False, server_default="pending")
    reconciliation_alerted_at = Column(DateTime(timezone=True), nullable=True)

    blocks = relationship("TransactionBlock", back_populates="transaction", cascade="all, delete-orphan")


class TransactionBlock(Base):
    """Transaction block information tracking"""
    __tablename__ = "transaction_block"

    id = Column(Integer, primary_key=True, index=True)
    transaction_id = Column(String(255), nullable=False)  # Business ID (varchar) - kept for business logic
    transaction_fk = Column(Integer, ForeignKey("transaction.id"), nullable=False)  # Foreign key (integer)
    block_number = Column(Integer, nullable=False)
    batch_size = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    transaction = relationship("Transaction", foreign_keys=[transaction_fk], back_populates="blocks")
    files = relationship("FileInfo", back_populates="block")
