"""Offline tests for gravure_upload_server (direct-to-NAS upload over Tailscale).

No ERP, no NAS, no network required — a fake ERP and a temp folder stand in.
Run:  python scripts/test_upload_server.py
"""

import hashlib
import io
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))

import gravure_upload_server as us  # noqa: E402

fail = 0


def check(name, cond, detail=""):
    global fail
    if cond:
        print(f"  OK    {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {detail}")


def sha(b):
    return hashlib.sha256(b).hexdigest()


class FakeErp:
    def __init__(self, root, rows, job_folder, workflow_state="Folders Created"):
        self.root = root
        self.rows = rows                  # name -> row dict (mutable)
        self.job_folder = job_folder
        self.workflow_state = workflow_state
        self.stages = []
        self.actions = []
        self.updates = []

    def get_settings(self):
        return {"nas_root": str(self.root), "allowed_root_name": "KGAUTOMATION"}

    def get_doc(self, doctype, name):
        if doctype == "Gravure Job":
            files = [dict(v, name=k) for k, v in self.rows.items()]
            return {
                "name": name,
                "workflow_state": self.workflow_state,
                "job_folder": str(self.job_folder),
                "files": files,
                "stages": list(self.stages),
            }
        raise AssertionError(f"unexpected doctype {doctype}")

    def update(self, doctype, name, payload):
        self.updates.append((doctype, name, dict(payload)))
        if doctype == "Gravure File":
            self.rows[name].update(payload)
        elif doctype == "Gravure Job":
            if "stages" in payload:
                self.stages = list(payload["stages"])
        else:
            raise AssertionError(f"unexpected update {doctype}")

    def apply_action(self, doctype, name, action):
        self.actions.append((doctype, name, action))
        if doctype == "Gravure Job" and action == "Receive Artwork":
            self.workflow_state = "Files Received"


def ticket(row_name, job_name, filename, role="Customer", subfolder="Customer Files",
           now=None, ttl=900, state="Pending"):
    now = int(now if now is not None else time.time())
    token = "a" * 32
    note = f"gravure-upload-v1|{token}|{now + ttl}"
    return {
        "name": row_name,
        "parent": job_name,
        "role": role,
        "state": state,
        "filename": filename,
        "size": "0",
        "sha256": "",
        "full_path": "",
        "version": 1,
        "subfolder": subfolder,
        "uploaded_by": "cs@example.com",
        "uploaded_on": "",
        "erp_file": "",
        "attempts": 0,
        "error": "",
        "note": note,
        "owner": "cs@example.com",
    }, token


def expect_error(name, fn, status):
    try:
        fn()
        check(name, False, "no error raised")
    except us.UploadError as exc:
        check(name, exc.status == status, f"got {exc.status}: {exc.message}")


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "KGAUTOMATION"
        job = root / "2626" / "August" / "JPINX" / "NIMI STUMP BAT 3"
        for sub in ("Customer Files", "Kreativ Files", "JPG", "Artpro Approved"):
            (job / sub).mkdir(parents=True)

        row1, token = ticket("row-1", "JOB", "artwork.pdf")
        erp = FakeErp(root, {"row-1": row1}, job)
        svc = us.UploadService(erp, max_upload_bytes=1024 * 1024)

        print("= 1. first upload -> NAS file, Received row, Files Received")
        data = b"FIRST ARTWORK BYTES" * 100
        res = svc.handle_upload("JOB", "row-1", token, len(data), io.BytesIO(data))
        check("response ok", res["state"] == "Received" and res["sha256"] == sha(data))
        target = job / "Customer Files" / "artwork.pdf"
        check("file written in Customer Files", target.is_file() and target.read_bytes() == data)
        check("no .part leftovers", not any(us.TEMP_MARKER in p.name for p in target.parent.iterdir()))
        check("row Received/full_path/sha/version",
              row1["state"] == "Received" and row1["full_path"] == str(target)
              and row1["sha256"] == sha(data) and row1["version"] == 1,
              str({k: row1.get(k) for k in ("state", "full_path", "version")}))
        check("uploaded_by is ticket owner", row1["uploaded_by"] == "cs@example.com")
        check("ticket note cleared", row1["note"] == "")
        check("workflow advanced", erp.actions == [("Gravure Job", "JOB", "Receive Artwork")])
        check("stage row recorded", any(s.get("stage") == "Receive artwork" for s in erp.stages))
        check("ERP full_path stays POSIX for POSIX job folder",
              us.erp_full_path("/share/KGAUTOMATION/x", Path("/share/KGAUTOMATION/x/a.pdf"))
              == "/share/KGAUTOMATION/x/a.pdf")

        print("\n= 2. replacing same name -> Superseded old row, version 2")
        row2, token2 = ticket("row-2", "JOB", "artwork.pdf")
        erp.rows["row-2"] = row2
        erp.workflow_state = "Files Received"
        data2 = b"SECOND VERSION - DIFFERENT" * 50
        res2 = svc.handle_upload("JOB", "row-2", token2, len(data2), io.BytesIO(data2))
        check("target content replaced", target.read_bytes() == data2)
        check("still one file, no _v2", sorted(p.name for p in target.parent.iterdir()) == ["artwork.pdf"],
              str(sorted(p.name for p in target.parent.iterdir())))
        check("row-2 Received v2", row2["state"] == "Received" and row2["version"] == 2,
              f"{row2.get('state')} v{row2.get('version')}")
        check("row-2 note records old sha",
              "Replaced existing file" in row2["note"] and sha(data)[:16] in row2["note"],
              row2.get("note", ""))
        check("row-1 Superseded", row1["state"] == "Superseded", row1.get("state", ""))
        check("workflow not advanced again", len(erp.actions) == 1, str(erp.actions))

        print("\n= 3. identical content is NOT rewritten")
        row3, token3 = ticket("row-3", "JOB", "artwork.pdf")
        erp.rows["row-3"] = row3
        mtime_before = target.stat().st_mtime_ns
        res3 = svc.handle_upload("JOB", "row-3", token3, len(data2), io.BytesIO(data2))
        check("mtime unchanged", target.stat().st_mtime_ns == mtime_before)
        check("row-3 Received", row3["state"] == "Received")
        check("row-3 note says identical", "Identical content" in row3["note"], row3.get("note", ""))
        check("row-2 still active", row2["state"] == "Received")

        print("\n= 4. invalid tickets are rejected without touching the NAS")
        row4, token4 = ticket("row-4", "JOB", "new.pdf")
        erp.rows["row-4"] = row4
        expect_error("wrong token -> 403",
                     lambda: svc.handle_upload("JOB", "row-4", "b" * 32, 5, io.BytesIO(b"hello")), 403)
        row5, token5 = ticket("row-5", "JOB", "expired.pdf", now=time.time() - 5000, ttl=10)
        erp.rows["row-5"] = row5
        expect_error("expired ticket -> 410",
                     lambda: svc.handle_upload("JOB", "row-5", token5, 5, io.BytesIO(b"hello")), 410)
        expect_error("already Received row -> 409",
                     lambda: svc.handle_upload("JOB", "row-1", token, 5, io.BytesIO(b"hello")), 409)
        expect_error("oversized file -> 413",
                     lambda: svc.handle_upload("JOB", "row-4", token4, 2 * 1024 * 1024,
                                               io.BytesIO(b"x" * 10)), 413)
        expect_error("interrupted body -> 400",
                     lambda: svc.handle_upload("JOB", "row-4", token4, 10, io.BytesIO(b"abc")), 400)
        check("failed upload marked Failed in ERP", row4["state"] == "Failed",
              row4.get("state", ""))
        check("no partial file for failed upload", not (job / "Customer Files" / "new.pdf").exists())
        check("no .part leftovers after failures",
              not any(us.TEMP_MARKER in p.name for p in (job / "Customer Files").iterdir()))

        print("\n= 5. filename is sanitised and cannot escape the subfolder")
        row6, token6 = ticket("row-6", "JOB", "..\\..\\evil.pdf")
        erp.rows["row-6"] = row6
        data6 = b"EVIL NAME"
        res6 = svc.handle_upload("JOB", "row-6", token6, len(data6), io.BytesIO(data6))
        check("written as evil.pdf inside Customer Files",
              (job / "Customer Files" / "evil.pdf").read_bytes() == data6, res6.get("full_path", ""))
        check("nothing written outside", not (root / "2626" / "evil.pdf").exists())

        print("\n= 6. role/subfolder mismatch and missing folder are refused")
        row7, token7 = ticket("row-7", "JOB", "x.pdf", role="Customer", subfolder="JPG")
        erp.rows["row-7"] = row7
        expect_error("subfolder mismatch -> 400",
                     lambda: svc.handle_upload("JOB", "row-7", token7, 3, io.BytesIO(b"abc")), 400)
        erp.job_folder = root / "2626" / "August" / "JPINX" / "DOES NOT EXIST"
        row8, token8 = ticket("row-8", "JOB", "y.pdf")
        erp.rows["row-8"] = row8
        expect_error("missing job folder -> 409",
                     lambda: svc.handle_upload("JOB", "row-8", token8, 3, io.BytesIO(b"abc")), 409)
        erp.job_folder = job

        print("\n= 7. re-upload after a Failed attempt works (new ticket)")
        row9, token9 = ticket("row-9", "JOB", "new.pdf")
        erp.rows["row-9"] = row9
        data9 = b"NEW FILE AFTER FAILURE"
        res9 = svc.handle_upload("JOB", "row-9", token9, len(data9), io.BytesIO(data9))
        check("row-9 Received", row9["state"] == "Received" and res9["size"] == len(data9))

        print("\n= 8. HTTP layer: health, CORS preflight, upload, wrong origin")
        import http.client
        import json
        import threading
        srv = us.build_server("127.0.0.1", 0, svc)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/health")
            r = conn.getresponse()
            body = json.loads(r.read())
            check("health 200 ok", r.status == 200 and body.get("ok") is True)

            conn.request("OPTIONS", "/upload", headers={
                "Origin": "https://krunal.kreativgravures.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Gravure-Job, X-Gravure-Row, X-Gravure-Token",
            })
            r = conn.getresponse()
            r.read()
            check("preflight 204 + CORS origin",
                  r.status == 204 and
                  r.getheader("Access-Control-Allow-Origin") == "https://krunal.kreativgravures.com",
                  f"{r.status} {r.getheader('Access-Control-Allow-Origin')}")
            check("preflight allows custom headers",
                  "X-Gravure-Token" in (r.getheader("Access-Control-Allow-Headers") or ""))

            row10, token10 = ticket("row-10", "JOB", "http.pdf")
            erp.rows["row-10"] = row10
            data10 = b"HTTP UPLOAD BODY" * 10
            conn.request("POST", "/upload", body=data10, headers={
                "Origin": "https://krunal.kreativgravures.com",
                "Content-Type": "application/octet-stream",
                "X-Gravure-Job": "JOB",
                "X-Gravure-Row": "row-10",
                "X-Gravure-Token": token10,
            })
            r = conn.getresponse()
            body = json.loads(r.read())
            check("http upload 200 + row Received",
                  r.status == 200 and body.get("ok") is True and row10["state"] == "Received",
                  f"{r.status} {body}")
            check("upload response CORS origin",
                  r.getheader("Access-Control-Allow-Origin") == "https://krunal.kreativgravures.com")

            row11, token11 = ticket("row-11", "JOB", "bad-origin.pdf")
            erp.rows["row-11"] = row11
            conn.request("POST", "/upload", body=b"abc", headers={
                "Origin": "https://evil.example.com",
                "X-Gravure-Job": "JOB",
                "X-Gravure-Row": "row-11",
                "X-Gravure-Token": token11,
            })
            r = conn.getresponse()
            r.read()
            check("wrong origin -> 403", r.status == 403, str(r.status))
            check("wrong origin row untouched", row11["state"] == "Pending")
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()

    print(f"\n{'ALL PASSED' if not fail else str(fail) + ' FAILED'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
