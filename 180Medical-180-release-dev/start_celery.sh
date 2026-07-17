#!/bin/bash
# =============================================================================
# Start Celery Worker for 180Medical Backend
# =============================================================================
# This script starts the Celery worker that processes document uploads
# =============================================================================

echo "🚀 Starting Celery Worker for 180Medical..."
echo ""

# Activate virtual environment
source venv/bin/activate

# Check if RabbitMQ is running
if ! systemctl is-active --quiet rabbitmq-server; then
    echo "❌ RabbitMQ is not running!"
    echo "   Starting RabbitMQ..."
    sudo systemctl start rabbitmq-server
    sleep 2
fi

echo "✅ RabbitMQ is running"
echo ""

# Load environment variables from .env file
if [ -f .env ]; then
    echo "📄 Loading environment variables from .env file..."
    export $(grep -v '^#' .env | xargs)
    echo "✅ Environment variables loaded"
else
    echo "⚠️  Warning: .env file not found"
    echo "   Using default values..."
fi

echo "📋 Celery Configuration:"
echo "   Broker: amqp://guest:guest@localhost:5672//"
echo "   Queues: upload_queue, process_queue, highlight_queue"
echo "   Beat: enabled"
echo ""

echo "🔄 Starting Celery worker..."
echo "   Press Ctrl+C to stop"
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# Start Celery Beat in the background so scheduled tasks run in the same script
./venv/bin/celery -A app.core.celery beat \
    --loglevel=info \
    > celery-beat.log 2>&1 &

BEAT_PID=$!
echo "✅ Celery Beat started (PID: $BEAT_PID)"
echo "   Logs: celery-beat.log"
echo ""

cleanup() {
    echo ""
    echo "🛑 Stopping Celery Beat..."
    kill "$BEAT_PID" 2>/dev/null
}

trap cleanup EXIT INT TERM

# Start Celery worker with all 3 queues
# Added priority settings to match start_worker.py logic
./venv/bin/celery -A app.core.celery worker \
    -Q upload_queue,process_queue,highlight_queue \
    --loglevel=info \
    --concurrency=2 \
    --prefetch-multiplier=1 \
    -O fair

# Note: Removed --pool=solo (it is for Windows). 
# Linux defaults to 'prefork' which is better for performance.
