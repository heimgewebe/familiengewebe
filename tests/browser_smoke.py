"""Optional real-browser regression test, synthetic loopback only."""
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from familiengewebe.server import create_server

def main():
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    node = shutil.which("node")
    if not chrome or not node:
        raise RuntimeError("Chrome/Chromium and Node.js 22+ required")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        with create_server(path / "family.sqlite3", {"demo-a":"A"*40,"demo-b":"B"*40}, port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            profile = path / "profile"
            with (path / "chrome.log").open("w+") as log:
                process = subprocess.Popen([chrome, "--headless", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-networking",
                    "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                    f"--user-data-dir={profile}", "about:blank"],
                    stdout=log, stderr=log)
                try:
                    marker = profile / "DevToolsActivePort"
                    for _ in range(100):
                        if marker.exists():
                            break
                        if process.poll() is not None:
                            raise RuntimeError("Chrome exited before debug endpoint")
                        time.sleep(.1)
                    port = marker.read_text().splitlines()[0]
                    script = Path(__file__).with_name("browser_smoke.mjs")
                    subprocess.run([node, str(script), port, str(server.server_port)], check=True, timeout=60)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    server.shutdown()
                    thread.join(timeout=3)
if __name__ == "__main__":
    main()
