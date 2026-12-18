import subprocess
import sys

if __name__ == "__main__":
    proc = subprocess.Popen([sys.executable, "main.py", "--with-api"])
    print(f"Started agent with PID: {proc.pid}")
    proc.wait()
