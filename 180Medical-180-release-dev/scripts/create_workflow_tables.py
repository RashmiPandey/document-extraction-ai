"""
Create workflow tables for LangGraph document processing

Run this script to create the necessary tables:
python scripts/create_workflow_tables.py
"""
import sys
import os

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Import directly to avoid circular imports
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base
from app.core.config import settings

# Create engine directly
DATABASE_URL = (
    settings.database_url
    .replace("+asyncpg", "")
    .replace("postgresql://", "postgresql+psycopg://")
)

engine = create_engine(DATABASE_URL, future=True)
Base = declarative_base()

# Import all models AFTER Base is created
from app.db.models.user import User
from app.db.models.template import Template
from app.db.models.transaction import Transaction, TransactionBlock
from app.db.models.file import FileInfo
from app.db.models.audit import TemplateAudit, FileAudit
from app.db.models.token import PasswordResetToken
from app.db.models.ocr_result import OCRResult
from app.db.models.batch_extraction import BatchExtraction
from app.db.models.final_result import FinalResult
from app.db.models.file_template_run import FileTemplateRun
from app.db.models.template_run_result import TemplateRunResult
from app.db.models.template_run_batch_extraction import TemplateRunBatchExtraction

def create_tables():
    """Create all workflow tables"""
    print("Creating workflow tables...")
    
    # Create all tables
    User.__table__.create(bind=engine, checkfirst=True)
    Template.__table__.create(bind=engine, checkfirst=True)
    Transaction.__table__.create(bind=engine, checkfirst=True)
    TransactionBlock.__table__.create(bind=engine, checkfirst=True)
    FileInfo.__table__.create(bind=engine, checkfirst=True)
    TemplateAudit.__table__.create(bind=engine, checkfirst=True)
    FileAudit.__table__.create(bind=engine, checkfirst=True)
    PasswordResetToken.__table__.create(bind=engine, checkfirst=True)
    OCRResult.__table__.create(bind=engine, checkfirst=True)
    BatchExtraction.__table__.create(bind=engine, checkfirst=True)
    FinalResult.__table__.create(bind=engine, checkfirst=True)
    FileTemplateRun.__table__.create(bind=engine, checkfirst=True)
    TemplateRunResult.__table__.create(bind=engine, checkfirst=True)
    TemplateRunBatchExtraction.__table__.create(bind=engine, checkfirst=True)
    
    print("✅ Tables created successfully:")
    print("  - users")
    print("  - templates")
    print("  - transaction")
    print("  - transaction_block")
    print("  - file_info")
    print("  - template_audit")
    print("  - file_audit")
    print("  - password_reset_tokens")
    print("  - ocr_results")
    print("  - batch_extractions")
    print("  - final_results")
    print("  - file_template_runs")
    print("  - template_run_results")
    print("  - template_run_batch_extractions")

if __name__ == "__main__":
    create_tables()
