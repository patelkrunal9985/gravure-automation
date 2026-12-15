import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

# Check DocPerm for Gravure File via direct resource
try:
    perms = fr.get_list("DocPerm", ["role", "read", "write", "create", "delete"], [["parent", "=", "Gravure File"]], limit=20)
    print("DocPerm entries for Gravure File:", len(perms))
    for p in perms:
        print(f'  {p["role"]:25} r={p.get("read")} w={p.get("write")} c={p.get("create")} d={p.get("delete")}')
except Exception as e:
    print("Error:", str(e)[:300])
