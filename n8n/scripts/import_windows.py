#!/usr/bin/env python3
"""Import n8n workflows from Windows PowerShell."""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

API_KEY = os.environ.get("N8N_API_KEY")
N8N_URL = os.environ.get("N8N_BASE_URL", "http://localhost:5678").rstrip("/")
if not API_KEY:
    raise SystemExit("N8N_API_KEY is required")
WF_DIR = pathlib.Path(__file__).resolve().parents[1] / "workflows"

errors = 0
for f in sorted(WF_DIR.glob("*.json")):
    data = json.loads(f.read_text(encoding="utf-8"))
    # n8n 2.x: these fields are read-only on create
    for ro in ("active", "meta", "id", "versionId", "updatedAt", "createdAt"):
        data.pop(ro, None)
    body = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(
        f"{N8N_URL}/api/v1/workflows",
        data=body,
        headers={"Content-Type": "application/json", "X-N8N-API-KEY": API_KEY},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read())
            print(f"OK  {f.name}  id={resp.get('id')}")
    except urllib.error.HTTPError as e:
        err = e.read().decode()
        print(f"ERR {f.name}  status={e.code}  body={err[:400]}")
        errors += 1

if errors:
    print(f"\n{errors} workflow(s) failed to import.")
    sys.exit(1)
else:
    print("\nAll 7 workflows imported successfully.")
