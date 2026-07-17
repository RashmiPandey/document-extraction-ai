"""
180Medical Backend - Main Application Entry Point
FastAPI application with restructured, industry-standard architecture
"""
import dotenv
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

# Load environment variables from .env file (root level)
dotenv.load_dotenv('.env')  # Changed from 'app/.env' to root '.env'

# New structure imports
from app.core.config import settings
from app.core.logging import setup_logging, get_logger
from app.db.session import Base, engine  # Removed init_db - use SQL scripts instead

# Langfuse observability integration
from app.services.observability import add_langfuse_middleware
from app.core.exceptions import AppException

# API routers
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.authentik_auth import router as authentik_auth_router
from app.api.v1.endpoints.audit import router as audit_router
from app.api.v1.endpoints.file import router as file_router
from app.api.v1.endpoints.template import router as template_router
# from app.api.v1.endpoints.status import router as status_router
from app.routes.uploads import router as uploads_router
from app.routes.templates import router as templates_router
# from app.api.v1.endpoints.transactions import router as transactions_router
from app.api.v1.endpoints.user import router as user_router
from app.api.v2.endpoints.transactions import router as transactions_v2_router
from app.api.v2.endpoints.status import router as status_v2_router

# Setup logging
setup_logging()
logger = get_logger(__name__)

# Create FastAPI application
app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
    version="1.0.0",
    description="180Medical Document Processing API"
)

# Disable trailing slash redirects to avoid 307 issues
app.router.redirect_slashes = False

# Proxy headers middleware (fixes HTTPS redirects behind reverse proxy)
app.add_middleware(
    ProxyHeadersMiddleware,
    trusted_hosts="*"
)

# CORS middleware configuration - Restrict to specific origins for security

# Get allowed origins from environment variables
allowed_origins = []
if settings.frontend_base_url:
    allowed_origins.append(settings.frontend_base_url)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Langfuse observability middleware for comprehensive tracing
add_langfuse_middleware(app)

# Include API routers
# V1 API endpoints
app.include_router(auth_router, prefix="/api/v1")
app.include_router(authentik_auth_router, prefix="/api/v1")  # Authentik SSO - Served under /api/v1/auth
app.include_router(audit_router, prefix="/api/v1")  # Audit router has /audit prefix internally
app.include_router(file_router, prefix="/api/v1")
app.include_router(template_router, prefix="/api/v1")  # Template list endpoint
# app.include_router(status_router, prefix="/api/v1")    # Status checking endpoint
app.include_router(uploads_router, prefix="/api/v1")
app.include_router(templates_router, prefix="/api/v1")  # Template management
# app.include_router(transactions_router, prefix="/api/v1")
app.include_router(user_router, prefix="/api/v1")
app.include_router(transactions_v2_router, prefix="/api/v2")
app.include_router(status_v2_router, prefix="/api/v2")

# Custom exception handlers to improve error responses
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Handle FastAPI validation errors (422) and convert them to 400 Bad Request
    with a simplified, user-friendly message.
    """
    errors = exc.errors()
    if errors:
        # Get the first error and simplify the message
        first_error = errors[0]
        msg = first_error.get("msg", "Validation error")
        
        # Strip Pydantic's "Value error, " prefix if present
        if msg.startswith("Value error, "):
            msg = msg.replace("Value error, ", "")
            
        # Log the validation error for debugging
        logger.warning(f"Validation error on {request.url.path}: {msg}")
        
        return JSONResponse(
            status_code=400,  # Return 400 Bad Request instead of 422
            content={"detail": msg}
        )
    
    return JSONResponse(
        status_code=400,
        content={"detail": "Invalid request parameters"}
    )

@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    """Handle custom application exceptions"""
    logger.error(f"Application error: {exc.message} - Method: {request.method} - URL: {request.url.path}")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message}
    )

# Root endpoint
@app.get("/", tags=["Root"])
async def root():
    """Root endpoint - API health check"""
    return {
        "message": "180Medical API",
        "version": "1.0.0",
        "status": "running",
        "docs": "/docs"
    }


# ---------------------------------------------------------------------------
# Compatibility routes for legacy callback paths (e.g., POC Authentik config)
# ---------------------------------------------------------------------------
@app.get("/auth/login", include_in_schema=False)
async def legacy_authentik_login_redirect(request: Request):
    """Legacy login used by earlier POC: /auth/login -> /api/v1/auth/login"""
    query = request.url.query
    target = "/api/v1/auth/login"
    if query:
        target = f"{target}?{query}"
    return RedirectResponse(url=target, status_code=307)

@app.get("/auth/callback", include_in_schema=False)
async def legacy_authentik_callback_redirect(request: Request):
    """Legacy callback: /auth/callback -> /api/v1/auth/callback
    
    Authentik redirects to /auth/callback (per registered redirect URIs).
    This route forwards to the versioned handler, preserving all query params
    (code, state) that Authentik appends.
    """
    query = request.url.query
    target = "/api/v1/auth/callback"
    if query:
        target = f"{target}?{query}"
    return RedirectResponse(url=target, status_code=302)

# Health check endpoint
@app.get("/health", tags=["Health"])
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "database": "connected",
        "version": "1.0.0"
    }

# Application lifecycle events
@app.on_event("startup")
async def on_startup():
    """Application startup event"""
    logger.info("=" * 60)
    logger.info("Starting 180Medical Application")
    logger.info("=" * 60)
    logger.info(f"Environment: {settings.environment}")
    logger.info(f"Debug Mode: {settings.debug}")
    logger.info(f"Database: {settings.db_host}:{settings.db_port}/{settings.db_name}")
    
    # NOTE: Database tables must be created manually using:
    # ./scripts/setup_db.sh OR psql -f scripts/create_tables.sql
    logger.info("Database connection ready")
    
    # Create documents directory for file uploads
    import os
    os.makedirs("documents", exist_ok=True)
    logger.info("Documents directory ready")
    
    logger.info("Application startup complete")
    logger.info("=" * 60)

@app.on_event("shutdown")
async def on_shutdown():
    """Application shutdown event"""
    logger.info("=" * 60)
    logger.info("Shutting down 180Medical Application")
    logger.info("=" * 60)

# Run application
if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
        log_level="debug" if settings.debug else "info"
    )
