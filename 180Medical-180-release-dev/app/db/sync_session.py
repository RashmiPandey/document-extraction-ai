from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings
import logging
logger = logging.getLogger(__name__)
DATABASE_URL = (
    settings.database_url
    .replace("+asyncpg", "")
    .replace("postgresql://", "postgresql+psycopg://")
)

engine = create_engine(
    DATABASE_URL,
    future=True,
)

logger.info("CELERY SYNC DB URL initialized: %s", engine.url)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)
