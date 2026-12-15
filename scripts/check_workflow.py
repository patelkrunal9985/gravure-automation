import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
for t in wf["transitions"]:
    print(f'{t["state"]:24} --{t["action"]!r:26}--> {t["next_state"]:24}  role={t.get("allowed")!r}')
