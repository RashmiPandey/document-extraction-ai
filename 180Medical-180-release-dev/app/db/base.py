"""Database base imports - Import all models here for Alembic"""
from app.db.session import Base

# Import all models so Alembic can detect them
from app.db.models.user import User  # noqa
from app.db.models.file import FileInfo  # noqa
from app.db.models.token import PasswordResetToken  # noqa
from app.db.models.audit import FileAudit, TemplateAudit  # noqa
# Add more model imports as you create them

__all__ = ["Base"]
