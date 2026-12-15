import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

# Check DocPerm on Gravure File
perms = fr.get_list("DocPerm", ["role", "read", "write", "create", "delete"], [["parent", "=", "Gravure File"]], limit=0)
for p in perms:
    print(f'{p["role"]:30} r={p.get("read")} w={p.get("write")} c={p.get("create")} d={p.get("delete")}')
