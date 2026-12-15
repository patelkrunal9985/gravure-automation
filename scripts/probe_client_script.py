"""Probe C: does a Client Script on Gravure Job actually execute in the browser?

Creates one harmless script (it only writes a window variable and logs a line),
verifies it in the browser, then removes it. Nothing on the DocType changes.

Usage:
  python scripts/probe_client_script.py create
  python scripts/probe_client_script.py delete
  python scripts/probe_client_script.py status
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NAME = "Gravure Artwork Upload Probe"
DT = "Gravure Job"

SCRIPT = r"""
frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        window.__gravureProbe = {
            ran: true,
            docname: frm.doc.name,
            state: frm.doc.workflow_state || null,
            fileUploader: typeof frappe.ui.FileUploader,
            fileUploaderNew: typeof frappe.ui.FileUploader === "function",
            canCreateFile: frappe.model.can_create("File"),
            canWriteJob: frappe.model.can_write("Gravure Job"),
            canDeleteFile: frappe.model.can_delete("File"),
            user: frappe.session.user,
            gravureRoles: (frappe.boot.user.roles || []).filter(
                (r) => r.indexOf("Gravure") === 0
            )
        };
        console.log("GRAVURE_PROBE " + JSON.stringify(window.__gravureProbe));
    }
});
"""

cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()

if cmd == "create":
    if fr.exists("Client Script", NAME):
        print("already exists:", NAME)
    else:
        out = fr.insert({
            "doctype": "Client Script",
            "name": NAME,
            "dt": DT,
            "view": "Form",
            "enabled": 1,
            "script": SCRIPT,
        })
        print("created:", out.get("name"))
    row = fr.get("/api/resource/Client%20Script/" + NAME.replace(" ", "%20"))
    print("  dt      :", row.get("dt"))
    print("  view    :", row.get("view"))
    print("  enabled :", row.get("enabled"))

elif cmd == "delete":
    if fr.exists("Client Script", NAME):
        fr.delete_doc("Client Script", NAME)
        print("deleted:", NAME)
    else:
        print("not present:", NAME)
    print("exists now:", fr.exists("Client Script", NAME))

else:
    rows = fr.get_list("Client Script", ["name", "dt", "enabled", "view"],
                       [["name", "=", NAME]], limit=0)
    print("rows matching probe:", rows or "none")
