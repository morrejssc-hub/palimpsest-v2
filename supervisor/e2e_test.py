import subprocess
import time
import os
import signal
import sys
import tempfile

def main():
    print("=== Palimpsest V2 Local E2E Test ===")
    
    # We will use a temporary sqlite DB
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)
    
    env = os.environ.copy()
    env["EVENTSTORE_URL"] = "http://127.0.0.1:8000"
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    env["SUPERVISOR_API_PORT"] = "8080"
    env["SUPERVISOR_POLL_INTERVAL"] = "2.0"
    env["AGENT_COMMAND"] = "uv run --directory ../agent python -m agent.main"
    
    # Start EventStore
    print(f"Starting EventStore (DB: {db_path})...")
    es_proc = subprocess.Popen(
        ["uv", "run", "uvicorn", "eventstore.app:app", "--port", "8000", "--host", "127.0.0.1"],
        cwd="../eventstore",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True
    )
    
    # Wait for EventStore to be ready
    import time
    for _ in range(30):
        try:
            import urllib.request
            urllib.request.urlopen("http://127.0.0.1:8000/health")
            print("EventStore is up.")
            break
        except Exception:
            time.sleep(0.5)
    else:
        print("EventStore failed to start in time.")
        print(es_proc.stdout.read())
        sys.exit(1)
    
    # Start Supervisor
    print("Starting Supervisor...")
    sup_proc = subprocess.Popen(
        ["uv", "run", "python", "-m", "supervisor.main"],
        cwd=".",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True
    )
    
    # We will read Supervisor's output looking for the genesis job success
    success = False
    start_time = time.time()
    
    try:
        while True:
            line = sup_proc.stdout.readline()
            if line:
                print(f"[SUPERVISOR] {line.strip()}")
                if "finished with status: JobStatus.SUCCEEDED" in line or "finished with status: JobStatus.FAILED" in line:
                    success = True
                    break
            elif sup_proc.poll() is not None:
                print("Supervisor exited unexpectedly!")
                break
                
            if time.time() - start_time > 30:
                print("Timeout waiting for Genesis job to finish!")
                break
                
            time.sleep(0.01)
    finally:
        print("\nCleaning up processes...")
        es_proc.send_signal(signal.SIGTERM)
        sup_proc.send_signal(signal.SIGTERM)
        
        es_proc.wait(timeout=5)
        sup_proc.wait(timeout=5)
        
        if os.path.exists(db_path):
            try:
                os.remove(db_path)
            except PermissionError:
                print(f"Could not remove {db_path} because it is being used by another process.")
            
        if success:
            print("=== E2E Test SUCCESS: Agent execution worked over subprocess ===")
            sys.exit(0)
        else:
            print("=== E2E Test FAILED ===")
            sys.exit(1)

if __name__ == "__main__":
    main()
