#!/bin/bash
# Setup script for Blue Pencil development environment

set -e

echo "=== Blue Pencil Development Setup ==="
echo ""

# Check for Python
if ! command -v python3 &> /dev/null; then
    echo "Error: Python 3 is not installed"
    exit 1
fi

echo "✓ Python 3 found: $(python3 --version)"

# Create/activate venv
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi

echo "Activating virtual environment..."
if [ -f ".venv/Scripts/activate" ]; then
    source .venv/Scripts/activate  # Windows (venv layout even under Git Bash)
else
    source .venv/bin/activate      # macOS/Linux
fi

# Install backend dependencies
echo ""
echo "Installing backend dependencies..."
cd backend
pip install -q -r requirements.txt
cd ..

echo "✓ Backend dependencies installed"

# Install frontend dependencies
echo ""
echo "Installing frontend dependencies..."
cd frontend
npm install
cd ..

echo "✓ Frontend dependencies installed"

# Check for .env file
if [ ! -f "backend/.env" ]; then
    echo ""
    echo "⚠ No .env file found. Copying from .env.example..."
    cp backend/.env.example backend/.env
    echo "Please update backend/.env with your configuration"
fi

echo ""
echo "=== Setup Complete ==="
echo ""
echo "Next steps:"
echo "  1. Set ANTHROPIC_API_KEY in backend/.env (the only external dependency)"
echo "  2. Ensure MongoDB is running (macOS: 'brew services start mongodb-community' — see docs/INSTALL-mac.md)"
echo "  3. Run: bash start-servers.sh"
