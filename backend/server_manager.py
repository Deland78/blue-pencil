"""
Server management utilities for development and testing.
Run this script to stop/start/restart the backend server reliably.
"""
import psutil
import subprocess
import sys
import time
import requests


def kill_process_on_port(port: int):
    """Kill any process using the specified port."""
    killed = False
    for proc in psutil.process_iter(['pid', 'name']):
        try:
            for conn in proc.net_connections():
                if conn.laddr.port == port:
                    print(f"Found process {proc.pid} ({proc.name()}) on port {port}")
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                        print(f"✅ Killed process {proc.pid}")
                        killed = True
                    except psutil.TimeoutExpired:
                        proc.kill()
                        print(f"⚠️  Force-killed process {proc.pid}")
                        killed = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, AttributeError):
            pass
    
    if not killed:
        print(f"No process found on port {port}")
    return killed


def is_server_running(port: int = 8000) -> bool:
    """Check if the backend server is responding."""
    try:
        response = requests.get(f"http://localhost:{port}/health", timeout=2)
        return response.status_code == 200
    except requests.exceptions.RequestException:
        return False


def stop_server(port: int = 8000):
    """Stop the backend server."""
    print(f"Stopping server on port {port}...")
    kill_process_on_port(port)
    time.sleep(1)
    if is_server_running(port):
        print("❌ Server still running!")
        return False
    print("✅ Server stopped")
    return True


def start_server(port: int = 8000):
    """Start the backend server."""
    if is_server_running(port):
        print(f"⚠️  Server already running on port {port}")
        return True
    
    print(f"Starting server on port {port}...")
    subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(port), "--reload", "--reload-dir", "app"],
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if hasattr(subprocess, 'CREATE_NEW_PROCESS_GROUP') else 0
    )
    
    # Wait for server to start
    for i in range(30):
        if is_server_running(port):
            print("✅ Server started successfully")
            return True
        time.sleep(1)
    
    print("❌ Server failed to start")
    return False


def restart_server(port: int = 8000):
    """Restart the backend server."""
    print("Restarting server...")
    stop_server(port)
    time.sleep(2)
    return start_server(port)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python server_manager.py [start|stop|restart|status]")
        sys.exit(1)
    
    command = sys.argv[1].lower()
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    
    if command == "stop":
        stop_server(port)
    elif command == "start":
        start_server(port)
    elif command == "restart":
        restart_server(port)
    elif command == "status":
        if is_server_running(port):
            print(f"✅ Server is running on port {port}")
        else:
            print(f"❌ Server is NOT running on port {port}")
    else:
        print(f"Unknown command: {command}")
        print("Usage: python server_manager.py [start|stop|restart|status]")
        sys.exit(1)
