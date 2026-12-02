import json
import os
from pathlib import Path
from .server import create_server

def main():
    os.umask(0o077)
    tokens = json.loads(os.environ["FAMILIENGEWEBE_TOKENS"])
    db = Path(os.environ["FAMILIENGEWEBE_DB"])
    if not db.is_absolute():
        raise ValueError("An absolute database path is required")
    with create_server(db, tokens) as server:
        print("Familiengewebe local demo: http://127.0.0.1:8765", flush=True)
        server.serve_forever()

if __name__ == "__main__":
    main()
