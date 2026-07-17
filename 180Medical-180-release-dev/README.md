# 180Medical Backend - AI-Powered Document Processing

> **Enterprise-grade FastAPI application with LangGraph-based multi-agent document processing**

## 🎯 Overview

180Medical Backend is a sophisticated document processing system that uses AI agents orchestrated by LangGraph to extract, analyze, and structure information from uploaded documents.

### Key Features

- ✅ **User Authentication** - JWT-based auth with refresh tokens
- ✅ **File Upload System** - Multi-file upload with validation
- 🔄 **Async Processing** - Celery + RabbitMQ for background jobs
- 🤖 **Multi-Agent System** - LangGraph-orchestrated AI agents
  - OCR Agent - Text extraction from images/PDFs
  - NER Agent - Named Entity Recognition
  - Mapping Agent - Intelligent data structuring
  - Rule Agent - Business rules validation
- 💾 **Dual Storage** - PostgreSQL for structured data + Vector DB for embeddings
- 📊 **Dashboard API** - File statistics and monitoring

---

## 🏗️ Architecture

```
User Upload → API → Celery Queue → LangGraph Workflow
                                        ↓
                    ┌─────────────────────────────────┐
                    │   OCR → NER → Mapping → Rule   │
                    └─────────────────────────────────┘
                                        ↓
                              PostgreSQL + Vector DB
```

### Tech Stack

- **API Framework**: FastAPI (async)
- **Database**: PostgreSQL (SQLAlchemy async)
- **Vector DB**: Milvus/Qdrant/pgvector
- **Task Queue**: Celery + Rabbit MQ
- **AI Orchestra**: LangGraph
- **LLM**: OpenAI/Claude/Ollama (configurable)
- **OCR**: Tesseract/PaddleOCR/AWS Textract (configurable)

---

## 📁 Project Structure

```
180Medical/
├── app/
│   ├── api/v1/endpoints/        # API routes (versioned)
│   ├── core/                    # Config, security, logging
│   ├── db/models/               # SQLAlchemy models
│   ├── schemas/                 # Pydantic schemas
│   ├── services/                # Business logic
│   ├── agents/                  # AI agents (plugin architecture)
│   ├── workflows/               # LangGraph workflows
│   ├── tasks/                   # Celery background tasks  
│   ├── integrations/            # External services (OCR, LLM, Vector DB)
│   └── utils/                   # Utilities
├── tests/                       # Test suite
├── docs/                        # Documentation
├── prompts/                     # LLM prompts
```

---

## 🚀 Quick Start

### Prerequisites

- Python 3.11+
- PostgreSQL 14+
- RabbitMQ (for Celery)
- Docker & Docker Compose (optional)

### Installation

```bash
# Clone repository
cd 180Medical

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy environment template
cp .env.example .env
# Edit .env with your configuration

# Run application (database tables auto-created on startup)
uvicorn app.main:app --reload
```

Visit: http://localhost:8000/docs for API documentation

---

## 🔧 Configuration

Key environment variables in `.env`:

```env
# Database
DB_HOST=localhost
DB_NAME=180medical
DB_USER=postgres
DB_PASSWORD=yourpassword

# Security
SECRET_KEY=your-secret-key-here
ACCESS_TOKEN_EXPIRES_MINUTES=15

# Celery
CELERY_BROKER_URL=amqp://guest:guest@localhost:5672//
EXTRACTION_RETENTION_DAYS=90  # Production/stage retention; leave empty if unused

# AI/ML
LLM_PROVIDER=openai  # or anthropic, ollama
LLM_API_KEY=your-api-key
OCR_PROVIDER=tesseract  # or paddle, aws_textract
VECTOR_DB_TYPE=milvus  # or qdrant, pgvector

# File Processing
MAX_FILE_SIZE_MB=20
MAX_FILES_PER_UPLOAD=10
```

---

## 📡 API Endpoints

### Authentication
- `POST /api/v1/auth/signup` - Register new user
- `POST /api/v1/auth/login` - Login
- `POST /api/v1/auth/refresh` - Refresh tokens
- `POST /api/v1/auth/reset-request` - Request password reset
- `POST /api/v1/auth/reset-password` - Reset password

### File Operations
- `POST /api/v1/uploads/files` - Upload files
- `GET /api/v1/uploads/status` - Get upload status
- `GET /api/v1/uploads/dashboard` - Dashboard statistics

---
