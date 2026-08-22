#!/bin/bash
# Start both backend and frontend servers in parallel

set -e

# Create/activate venv
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi

if [ -f ".venv/Scripts/activate" ]; then
    source .venv/Scripts/activate  # Windows (venv layout even under Git Bash)
else
    source .venv/bin/activate      # macOS/Linux
fi

# Check if backend .env is configured
if [ ! -f "backend/.env" ]; then
    echo "Error: backend/.env not found. Please run setup.sh first."
    exit 1
fi

# Warn if the API key still holds the .env.example placeholder
if grep -q "ANTHROPIC_API_KEY=sk-ant-xxxxxxxx" backend/.env; then
    echo "⚠ Warning: backend/.env still has the placeholder ANTHROPIC_API_KEY"
    echo "Please set a real ANTHROPIC_API_KEY in backend/.env"
fi

echo "=== Starting Blue Pencil Servers ==="
echo ""
echo "Backend will run on: http://127.0.0.1:8000"
echo "Frontend will run on: http://127.0.0.1:5173"
echo ""
echo "Press Ctrl+C to stop both servers"
echo ""

# Start both servers in the background
cd backend
echo "Starting backend server..."
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload &
BACKEND_PID=$!
cd ..

cd frontend
echo "Starting frontend server..."
npm run dev &
FRONTEND_PID=$!
cd ..

# Wait for both processes
wait_for_server() {
    local port=$1
    local name=$2
    local max_attempts=30
    local attempt=0

    while [ $attempt -lt $max_attempts ]; do
        if nc -z 127.0.0.1 $port 2>/dev/null; then
            echo "✓ $name is ready on port $port"
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 1
    done

    echo "✗ $name failed to start on port $port"
    return 1
}

# Give servers a moment to start
sleep 2

wait_for_server 8000 "Backend" || true
wait_for_server 5173 "Frontend" || true

echo ""
echo "=== Servers Started ==="
echo ""

# Handle Ctrl+C gracefully
trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null; echo 'Servers stopped'; exit 0" INT

# Wait for user interrupt
wait
