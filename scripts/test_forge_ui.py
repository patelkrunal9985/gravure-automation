#!/usr/bin/env python3
"""Offline tests for the Forge Files-tab client script.

Runs worker/gravure_files_tables.js in a headless Chromium/Edge page with a
small fake `frappe` stub, so the helper functions, HTML rendering, Forge queue
payloads and polling logic are exercised without ERP, NAS or a browser login.

Run:  python scripts/test_forge_ui.py
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS_PATH = ROOT / "worker" / "gravure_files_tables.js"

EDGE_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def find_browser() -> Path | None:
    env = (os.getenv("FORGE_TEST_BROWSER") or "").strip()
    if env and Path(env).is_file():
        return Path(env)
    for path in EDGE_CANDIDATES:
        if path.is_file():
            return path
    for name in ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


HARNESS = """<!doctype html>
<html><head><meta charset="utf-8"><title>Forge UI tests</title></head>
<body>
<pre id="forge-ui-result">PENDING</pre>
<script>
window.__results = { passed: 0, failed: [], errors: [] };
function check(name, cond, detail) {
    if (cond) { window.__results.passed += 1; }
    else { window.__results.failed.push(name + (detail ? " :: " + String(detail) : "")); }
}
window.__calls = [];
window.__alerts = [];
window.__msgprints = [];
window.__server = {
    settings: {},
    passes: [],
    insertName: "FP-2026-00001",
    failInsertFor: "",
    insertSeq: 0,
};
window.frappe = {
    ui: { form: { on: function () {} } },
    utils: {
        escape_html: function (v) {
            return String(v === null || v === undefined ? "" : v).replace(/[&<>"']/g, function (c) {
                return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
            });
        },
    },
    datetime: {
        str_to_obj: function (t) {
            if (!t) return null;
            var d = new Date(String(t).replace(" ", "T"));
            return isNaN(d.getTime()) ? null : d;
        },
    },
    call: function (opts) {
        var args = opts.args || {};
        window.__calls.push({ method: opts.method, args: args });
        if (opts.method === "frappe.client.insert") {
            var doc = args.doc || {};
            if (window.__server.failInsertFor && doc.source_file === window.__server.failInsertFor) {
                if (opts.error) {
                    opts.error({ responseJSON: { _server_messages: JSON.stringify([
                        JSON.stringify({ message: "simulated insert failure" })
                    ]) } });
                }
                return;
            }
            window.__server.insertSeq += 1;
            var saved = Object.assign({}, doc, {
                name: window.__server.insertName || ("FP-2026-0000" + window.__server.insertSeq),
                creation: "2026-12-17 12:00:00",
            });
            window.__server.passes.push(saved);
            if (opts.callback) opts.callback({ message: saved });
            return;
        }
        if (opts.method === "frappe.client.get") {
            if (opts.callback) opts.callback({ message: window.__server.settings });
            return;
        }
        if (opts.method === "frappe.client.get_list") {
            if (opts.callback) opts.callback({ message: window.__server.passes });
            return;
        }
        if (opts.callback) opts.callback({ message: null });
    },
    show_alert: function (opts) { window.__alerts.push(opts); },
    msgprint: function (opts) { window.__msgprints.push(opts); },
    session: { user: "operator@kreativgravures.com" },
    model: {},
};
</script>
<script>
__CLIENT_SCRIPT__
</script>
<script>
function insertCalls() {
    return window.__calls.filter(function (c) { return c.method === "frappe.client.insert"; });
}
function makeFrm(files) {
    return {
        doc: { name: "KG2526080117", job_folder: "/share/KGAUTOMATION/2526/August/JPINX/NIMI STUMP BAT 3", files: files },
        fields_dict: {},
        is_new: function () { return false; },
        is_dirty: function () { return false; },
        reload_doc: function () { this.__reloads = (this.__reloads || 0) + 1; },
    };
}
(async function () {
    try {
        // ---- action parsing -------------------------------------------------
        var actions = gravureForgeParseActions([
            { code: " Prepare ", label: "Prepare PDF", active: 1 },
            { code: "prepare", label: "duplicate", active: 1 },
            { code: "off", label: "Off", active: 0 },
            { code: "check", label: "", active: "1" },
        ]);
        check("parse keeps active unique codes", actions.length === 2
            && actions[0].code === "prepare" && actions[0].label === "Prepare PDF"
            && actions[1].code === "check" && actions[1].label === "check",
            JSON.stringify(actions));
        check("parse string JSON actions", gravureForgeParseActions(
            JSON.stringify([{ code: "x", label: "X", active: true }])).length === 1);
        check("parse rejects invalid JSON", gravureForgeParseActions("not-json").length === 0);
        check("truthy helper", gravureForgeTruthy("yes") && gravureForgeTruthy(1)
            && !gravureForgeTruthy("0") && !gravureForgeTruthy(""));

        // ---- pass ordering / grouping --------------------------------------
        var passes = [
            { name: "FP-1", source_file: "row1", status: "Failed", creation: "2026-12-17 09:00:00", error: "bad" },
            { name: "FP-3", source_file: "row1", status: "Working", creation: "2026-12-17 11:00:00", action_label: "Prepare PDF" },
            { name: "FP-2", source_file: "row2", status: "Done", creation: "2026-12-17 10:00:00", action_label: "Prepare PDF", output_file: "x_prepared.pdf" },
        ];
        var sortedPasses = gravureForgeSortPasses(passes);
        check("sort newest first", sortedPasses.map(function (p) { return p.name; }).join(",") === "FP-3,FP-2,FP-1");
        var grouped = gravureForgeGroupPasses(sortedPasses);
        check("group latest and active", grouped.row1.latest.name === "FP-3"
            && grouped.row1.active.name === "FP-3" && grouped.row1.all.length === 2);
        check("group done has no active", grouped.row2.latest.name === "FP-2"
            && grouped.row2.active === null);

        // ---- eligibility ----------------------------------------------------
        var baseRow = { name: "row1", filename: "graphics.pdf", full_path: "/x/KGAUTOMATION/job/Kreativ Files/graphics.pdf", sha256: "abc", state: "Received" };
        check("active pass blocks selection", gravureForgeRowEligible(baseRow, { byRow: grouped }) === false);
        check("normal row is eligible", gravureForgeRowEligible(baseRow, { byRow: {} }) === true);
        ["Pending", "Failed", "Superseded", "Missing"].forEach(function (state) {
            check("not eligible state " + state,
                gravureForgeRowEligible(Object.assign({}, baseRow, { state: state }), { byRow: {} }) === false);
        });
        check("not eligible missing sha", gravureForgeRowEligible(Object.assign({}, baseRow, { sha256: "" }), { byRow: {} }) === false);
        check("not eligible missing path", gravureForgeRowEligible(Object.assign({}, baseRow, { full_path: "  " }), { byRow: {} }) === false);
        check("not eligible missing filename", gravureForgeRowEligible(Object.assign({}, baseRow, { filename: "" }), { byRow: {} }) === false);
        check("not eligible missing name", gravureForgeRowEligible(Object.assign({}, baseRow, { name: "" }), { byRow: {} }) === false);

        // ---- elapsed time ---------------------------------------------------
        var realNow = Date.now;
        Date.now = function () { return new Date("2026-12-17T10:05:00").getTime(); };
        check("elapsed minutes/seconds", gravureForgeElapsed("2026-12-17 10:00:00") === "5:00",
            gravureForgeElapsed("2026-12-17 10:00:00"));
        check("elapsed hours", gravureForgeElapsed("2026-12-17 08:00:00") === "2:05:00",
            gravureForgeElapsed("2026-12-17 08:00:00"));
        check("elapsed invalid is blank", gravureForgeElapsed("") === "");
        Date.now = realNow;

        // ---- rendered HTML --------------------------------------------------
        var toolbar = gravureForgeToolbarHtml({
            enabled: true,
            actions: [{ code: "prepare", label: "<img src=x>" }, { code: "prep2", label: "Prep 2" }],
            selectedAction: "prepare", busy: false, error: "", byRow: {},
        });
        check("toolbar escapes action labels", toolbar.indexOf("<img") === -1
            && toolbar.indexOf("&lt;img src=x&gt;") !== -1);
        check("toolbar has Forge selected button", toolbar.indexOf("Forge selected") !== -1);
        check("toolbar hidden when disabled", gravureForgeToolbarHtml({ enabled: false }) === "");
        var noActions = gravureForgeToolbarHtml({ enabled: true, actions: [], selectedAction: "", busy: false, error: "" });
        check("toolbar warns when no actions", noActions.indexOf("no active Forge actions") !== -1);

        var activeStatus = gravureForgeStatusHtml({ name: "row1" }, { byRow: grouped });
        check("active status shows badge/label/timer", activeStatus.indexOf("Working") !== -1
            && activeStatus.indexOf("Prepare PDF") !== -1
            && activeStatus.indexOf("gravure-forge-elapsed") !== -1);
        var failedStatus = gravureForgeStatusHtml({ name: "row3" }, { byRow: { row3: {
            latest: { name: "FP-9", status: "Failed", action_label: "Prepare PDF", error: "<boom>", creation: "2026-12-17 09:00:00" },
            active: null, all: [],
        } } });
        check("failed status shows escaped error and Retry", failedStatus.indexOf("gravure-forge-retry") !== -1
            && failedStatus.indexOf('data-pass="FP-9"') !== -1
            && failedStatus.indexOf("<boom>") === -1
            && failedStatus.indexOf("&lt;boom&gt;") !== -1);
        var doneStatus = gravureForgeStatusHtml({ name: "row2" }, { byRow: grouped });
        check("done status shows output without Retry", doneStatus.indexOf("Done") !== -1
            && doneStatus.indexOf("x_prepared.pdf") !== -1
            && doneStatus.indexOf("gravure-forge-retry") === -1);
        check("no pass renders dash", gravureForgeStatusHtml({ name: "rowX" }, { byRow: {} }).indexOf("—") !== -1);

        // ---- refresh -> queue selected -------------------------------------
        window.__server.settings = {
            forge_enabled: 1,
            forge_station: "Forge",
            forge_actions: [{ code: "prepare", label: "Prepare PDF", active: 1 }],
            nas_smb_root: "\\\\NAS\\KGAUTOMATION",
        };
        window.__server.passes = [];
        window.__alerts = [];
        window.__msgprints = [];
        var frm = makeFrm([baseRow]);
        await gravureForgeRefresh(frm);
        var forge = gravureForgeState(frm);
        check("refresh loads enabled state, action and SMB root", forge.enabled
            && forge.actions.length === 1 && forge.actions[0].code === "prepare"
            && forge.smbRoot === "\\\\NAS\\KGAUTOMATION");

        forge.selectedAction = "prepare";
        forge.selected.add("row1");
        var callsBefore = insertCalls().length;
        await gravureForgeRunSelected(frm);
        var inserted = insertCalls()[callsBefore];
        var doc = inserted ? inserted.args.doc : {};
        check("Forge selected inserts one Queued Forge Pass", !!inserted
            && doc.doctype === "Forge Pass" && doc.job === "KG2526080117"
            && doc.source_file === "row1" && doc.source_filename === "graphics.pdf"
            && doc.source_path === baseRow.full_path && doc.source_sha256 === "abc"
            && doc.source_size === "" && doc.action_code === "prepare"
            && doc.action_label === "Prepare PDF"
            && doc.requested_by === "operator@kreativgravures.com"
            && doc.status === "Queued", JSON.stringify(doc));
        check("queue clears selection and notifies", !forge.selected.has("row1")
            && window.__alerts.some(function (a) { return /Forge queued 1 file/.test(a.message || ""); })
            && forge.busy === false);

        // ---- duplicate active pass is blocked in UI ------------------------
        window.__server.passes = [{
            name: "FP-2026-00002", source_file: "row1", status: "Queued",
            creation: "2026-12-17 12:00:00", action_label: "Prepare PDF",
            output_row: "", output_file: "", error: "",
        }];
        await gravureForgeRefresh(frm);
        forge.selected.add("row1"); // force a stale selection
        var beforeDup = insertCalls().length;
        window.__msgprints = [];
        await gravureForgeRunSelected(frm);
        check("duplicate active pass blocks new insert", insertCalls().length === beforeDup
            && window.__msgprints.length === 1
            && String(window.__msgprints[0].message || "").indexOf("already Queued") !== -1);

        // ---- Retry on a failed pass ---------------------------------------
        window.__server.passes = [{
            name: "FP-2026-00009", source_file: "row1", status: "Failed",
            action_code: "prepare", action_label: "Prepare PDF",
            creation: "2026-12-17 12:10:00", error: "station failed",
        }];
        window.__server.insertName = "FP-2026-00010";
        var retryFrm = makeFrm([baseRow]);
        await gravureForgeRefresh(retryFrm);
        var beforeRetry = insertCalls().length;
        await gravureForgeRetry(retryFrm, "FP-2026-00009");
        var retryCall = insertCalls()[beforeRetry];
        check("Retry queues a fresh Forge Pass", !!retryCall
            && retryCall.args.doc.source_file === "row1"
            && retryCall.args.doc.action_code === "prepare"
            && retryCall.args.doc.action_label === "Prepare PDF"
            && retryCall.args.doc.status === "Queued");

        // Retry refuses when the action is no longer active.
        window.__server.settings.forge_actions = [{ code: "prepare", label: "Prepare PDF", active: 0 }];
        window.__server.passes = [{
            name: "FP-2026-00011", source_file: "row1", status: "Failed",
            action_code: "prepare", action_label: "Prepare PDF",
            creation: "2026-12-17 12:15:00", error: "station failed",
        }];
        var inactiveFrm = makeFrm([baseRow]);
        await gravureForgeRefresh(inactiveFrm);
        var beforeInactive = insertCalls().length;
        window.__msgprints = [];
        await gravureForgeRetry(inactiveFrm, "FP-2026-00011");
        check("Retry blocked for inactive action", insertCalls().length === beforeInactive
            && window.__msgprints.length === 1
            && String(window.__msgprints[0].message || "").indexOf("no longer active") !== -1);

        // ---- polling picks up a Done pass and reloads the form ------------
        window.__server.settings.forge_actions = [{ code: "prepare", label: "Prepare PDF", active: 1 }];
        window.__server.settings.forge_enabled = 1;
        window.__server.passes = [];
        var pollFrm = makeFrm([baseRow]);
        await gravureForgeRefresh(pollFrm);
        window.__server.passes = [{
            name: "FP-2026-00003", source_file: "row1", status: "Done",
            action_code: "prepare", action_label: "Prepare PDF",
            output_row: "rowOut", output_file: "graphics_prepared.pdf",
            creation: "2026-12-17 12:20:00", error: "",
        }];
        gravureForgePollPasses(pollFrm);
        check("poll reloads once when Done output row is new", pollFrm.__reloads === 1,
            String(pollFrm.__reloads));
        gravureForgePollPasses(pollFrm);
        check("poll does not reload again for same pass signature", pollFrm.__reloads === 1,
            String(pollFrm.__reloads));

        // ---- disabled Forge hides controls --------------------------------
        window.__server.settings = {
            forge_enabled: 0,
            forge_station: "",
            forge_actions: [{ code: "prepare", label: "Prepare PDF", active: 1 }],
            nas_smb_root: "",
        };
        window.__server.passes = [];
        var disabledFrm = makeFrm([baseRow]);
        await gravureForgeRefresh(disabledFrm);
        var disabledForge = gravureForgeState(disabledFrm);
        check("disabled Forge loads no passes and renders no toolbar",
            disabledForge.enabled === false && disabledForge.passes.length === 0
            && gravureForgeToolbarHtml(gravureForgeView(disabledFrm)) === "");
    } catch (err) {
        window.__results.errors.push(String(err && err.stack ? err.stack : err));
    }
    document.getElementById("forge-ui-result").textContent = JSON.stringify(window.__results);
})();
</script>
</body></html>
"""


class TestForgeUiScript(unittest.TestCase):
    def test_ui_labels_have_no_old_engine_names(self):
        text = JS_PATH.read_text(encoding="utf-8")
        for banned in ("esko", "automation engine"):
            self.assertNotIn(banned, text.lower())
        self.assertIsNone(re.search(r"\bAE\b", text))

    def test_forge_controls_are_kreativ_files_only(self):
        text = JS_PATH.read_text(encoding="utf-8")
        self.assertIn('const isKreativ = t.subfolder === "Kreativ Files";', text)
        self.assertIn("isKreativ ? gravureForgeView(frm) : null", text)
        self.assertIn("gravureForgeToolbarHtml(forgeView)", text)
        self.assertIn("Forge selected", text)

    def test_ui_behavior_in_headless_browser(self):
        browser = find_browser()
        if browser is None:
            self.skipTest("no headless Chromium/Edge browser found")
        client_js = JS_PATH.read_text(encoding="utf-8")
        page = HARNESS.replace("__CLIENT_SCRIPT__", client_js)

        tmp = Path(tempfile.mkdtemp(prefix="forge_ui_test_")).resolve()
        self.addCleanup(shutil.rmtree, tmp, True)
        page_path = tmp / "forge_ui_test.html"
        page_path.write_text(page, encoding="utf-8")
        profile = tmp / "profile"
        profile.mkdir()

        cmd = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--user-data-dir=" + str(profile),
            "--virtual-time-budget=3000",
            "--dump-dom",
            page_path.as_uri(),
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=90,
        )
        if proc.returncode != 0:
            self.fail(f"browser exited {proc.returncode}\nstderr:\n{proc.stderr[-2000:]}")
        match = re.search(r'<pre id="forge-ui-result">(.*?)</pre>', proc.stdout, re.S)
        self.assertIsNotNone(match, f"result element not found in browser output:\n{proc.stdout[-2000:]}")
        payload = html.unescape(match.group(1)).strip()
        self.assertNotEqual(payload, "PENDING", "browser test script did not finish")
        result = json.loads(payload)
        self.assertEqual(result.get("errors"), [], "uncaught browser errors")
        self.assertEqual(result.get("failed"), [], "failed UI checks")
        self.assertGreaterEqual(result.get("passed", 0), 30, "unexpectedly few UI checks ran")


if __name__ == "__main__":
    unittest.main(verbosity=2)
