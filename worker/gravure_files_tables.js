/**
 * Gravure Job — Files tab: one table per NAS folder (Client Script)
 *
 * The single child table `files` stays the data store (hidden on the form); the
 * worker reads and writes it. These four tables are a filtered monitor over
 * frm.doc.files, one per sub-folder:
 *
 *   Customer Files | Kreativ Files | JPG | Artpro JPG (folder: Artpro Approved)
 *
 * Any row whose sub_folder is not one of those four is shown in an "Unfiled"
 * block with a warning, so a stray row can never silently disappear.
 *
 * Rows with state='Superseded' (replaced by a later upload of the same name)
 * are collapsed behind a "Show history" toggle, never deleted.
 * Rows with state='Missing' (file gone from the NAS for two scans) stay in
 * place with a red error note and cannot be queued for Forge.
 *
 * Forge (Kreativ Files only):
 *   - tick one or more file rows, choose a Forge action and click "Forge selected"
 *   - creates Forge Pass rows in ERP; the on-prem worker does the work
 *   - per-row Forge status, elapsed time while running, Retry on failure
 *   - this screen never talks to the processing station
 *
 * Display and Forge queueing only — file edits happen through the upload panel
 * or the worker.
 */

const GRAVURE_FOLDER_TABLES = [
    { subfolder: "Customer Files",  field: "files_customer", title: "Customer Files" },
    { subfolder: "Kreativ Files",   field: "files_kreativ",  title: "Kreativ Files" },
    { subfolder: "JPG",             field: "files_jpg",      title: "JPG" },
    { subfolder: "Artpro Approved", field: "files_artpro",   title: "Artpro JPG — folder: Artpro Approved" },
];

const GRAVURE_FORGE_ACTIVE = ["Queued", "Sent", "Working"];
const GRAVURE_FORGE_RETRYABLE = ["Failed", "Timed out", "Cancelled"];
const GRAVURE_FORGE_PASS_FIELDS = [
    "name", "job", "source_file", "source_filename", "action_code", "action_label",
    "status", "requested_on", "sent_on", "finished_on", "attempts", "error",
    "output_file", "output_row", "output_path", "creation",
];

frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        if (frm.is_new()) return;
        renderAllFileTables(frm);
        gravureForgeStartTimers(frm);
    },
    files_add(frm) {
        renderAllFileTables(frm);
    },
    files_remove(frm) {
        renderAllFileTables(frm);
    },
});

// ---------------------------------------------------------------------------
// Forge state helpers
// ---------------------------------------------------------------------------

function gravureForgeState(frm) {
    if (!frm.__gravureForge) {
        frm.__gravureForge = {
            enabled: false,
            station: "Forge",
            actions: [],
            passes: [],
            passesByRow: {},
            selected: new Set(),
            selectedAction: "",
            busy: false,
            error: "",
            smbRoot: "",
            passSig: "",
            loaded: false,
            polling: false,
            reloaded: new Set(),
        };
    }
    return frm.__gravureForge;
}

function gravureForgeTruthy(value) {
    if (typeof value === "string") {
        const v = value.trim().toLowerCase();
        return v === "1" || v === "true" || v === "yes" || v === "on";
    }
    return !!value;
}

function gravureForgeParseActions(raw) {
    let list = raw;
    if (typeof list === "string") {
        try { list = JSON.parse(list); } catch (e) { list = []; }
    }
    if (!Array.isArray(list)) return [];
    const seen = {};
    const out = [];
    list.forEach(function (a) {
        if (!a || !gravureForgeTruthy(a.active)) return;
        const code = String(a.code || "").trim().toLowerCase();
        if (!code || seen[code]) return;
        seen[code] = true;
        out.push({
            code: code,
            label: String(a.label || code).trim() || code,
            output_suffix: String(a.output_suffix || ""),
            result_state: String(a.result_state || "Converted"),
        });
    });
    return out;
}

function gravureForgeSortPasses(passes) {
    return (passes || []).slice().sort(function (a, b) {
        const ka = String((a && (a.creation || a.requested_on)) || "");
        const kb = String((b && (b.creation || b.requested_on)) || "");
        return kb.localeCompare(ka);
    });
}

function gravureForgeGroupPasses(passes) {
    const byRow = {};
    (passes || []).forEach(function (p) {
        const key = String((p && p.source_file) || "");
        if (!key) return;
        if (!byRow[key]) byRow[key] = { latest: p, active: null, all: [] };
        byRow[key].all.push(p);
        if (!byRow[key].active && GRAVURE_FORGE_ACTIVE.includes(String(p.status || ""))) {
            byRow[key].active = p;
        }
    });
    return byRow;
}

function gravureForgePassSignature(passes) {
    return JSON.stringify((passes || []).map(function (p) {
        return [
            p.name, p.status, p.finished_on, p.error, p.output_row,
            p.output_file, p.action_label,
        ];
    }));
}

function gravureForgeView(frm) {
    const forge = gravureForgeState(frm);
    if (!forge.passesByRow) forge.passesByRow = gravureForgeGroupPasses(forge.passes);
    return {
        enabled: forge.enabled,
        station: forge.station,
        actions: forge.actions,
        selectedAction: forge.selectedAction,
        busy: forge.busy,
        error: forge.error,
        selected: forge.selected,
        byRow: forge.passesByRow,
    };
}

function gravureForgeRowEligible(row, view) {
    if (!row || !row.name) return false;
    const state = String(row.state || "").trim();
    if (state === "Pending" || state === "Failed" || state === "Superseded"
        || state === "Missing") return false;
    if (!String(row.filename || "").trim()) return false;
    if (!String(row.full_path || "").trim()) return false;
    if (!String(row.sha256 || "").trim()) return false;
    const group = view && view.byRow ? view.byRow[row.name] : null;
    if (group && group.active) return false;
    return true;
}

function gravureForgeParseTime(value) {
    const text = String(value || "").trim();
    if (!text) return null;
    try {
        if (frappe.datetime && typeof frappe.datetime.str_to_obj === "function") {
            const d = frappe.datetime.str_to_obj(text);
            if (d && !isNaN(d.getTime())) return d;
        }
    } catch (e) { /* fall through to native parsing */ }
    const d = new Date(text.replace(" ", "T"));
    return isNaN(d.getTime()) ? null : d;
}

function gravureForgeElapsed(sinceStr) {
    const since = gravureForgeParseTime(sinceStr);
    if (!since) return "";
    const secs = Math.max(0, Math.floor((Date.now() - since.getTime()) / 1000));
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    const two = function (n) { return (n < 10 ? "0" : "") + n; };
    return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

function gravureForgeBadge(status) {
    const ev = frappe.utils.escape_html;
    const colors = {
        "Queued": ["#eef2f7", "#334155"],
        "Sent": ["#e0f2fe", "#075985"],
        "Working": ["#fef3c7", "#92400e"],
        "Done": ["#dcfce7", "#166534"],
        "Failed": ["#fee2e2", "#991b1b"],
        "Timed out": ["#fee2e2", "#991b1b"],
        "Cancelled": ["#f1f5f9", "#475569"],
    };
    const c = colors[status] || ["#f1f5f9", "#475569"];
    return `<span class="gravure-forge-badge" style="display:inline-block; padding:1px 6px; border-radius:10px; font-size:11px; font-weight:600; background:${c[0]}; color:${c[1]};">${ev(String(status || ""))}</span>`;
}

function gravureForgeStatusHtml(row, forgeView) {
    const ev = frappe.utils.escape_html;
    const group = forgeView && forgeView.byRow ? forgeView.byRow[row.name] : null;
    if (!group) return `<span class="text-muted">—</span>`;

    const active = group.active;
    if (active) {
        const since = active.status === "Queued"
            ? (active.requested_on || active.creation || "")
            : (active.sent_on || active.requested_on || active.creation || "");
        return `<div class="gravure-forge-cell">
            <div>${gravureForgeBadge(active.status)} <span style="font-size:12px;">${ev(active.action_label || active.action_code || "")}</span></div>
            <div class="text-muted" style="font-size:11.5px;">${ev(active.name || "")} · <span class="gravure-forge-elapsed" data-since="${ev(since)}">${ev(gravureForgeElapsed(since))}</span></div>
        </div>`;
    }

    const latest = group.latest;
    if (!latest) return `<span class="text-muted">—</span>`;

    if (latest.status === "Done") {
        return `<div class="gravure-forge-cell">
            <div>${gravureForgeBadge("Done")} <span style="font-size:12px;">${ev(latest.action_label || latest.action_code || "")}</span></div>
            <div class="text-muted" style="font-size:11.5px;" title="${ev(latest.output_file || "")}">${ev(latest.name || "")}${latest.output_file ? " · " + ev(latest.output_file) : ""}</div>
        </div>`;
    }

    const retryable = GRAVURE_FORGE_RETRYABLE.includes(String(latest.status || ""));
    const error = String(latest.error || "").trim();
    const shortErr = error.length > 90 ? error.slice(0, 87) + "..." : error;
    return `<div class="gravure-forge-cell">
        <div>${gravureForgeBadge(latest.status)} <span style="font-size:12px;">${ev(latest.action_label || latest.action_code || "")}</span>
        ${retryable ? `<button class="btn btn-xs btn-default gravure-forge-retry" data-pass="${ev(latest.name || "")}">Retry</button>` : ""}</div>
        ${shortErr ? `<div style="font-size:11.5px; color:#b91c1c;" title="${ev(error)}">${ev(shortErr)}</div>` : ""}
        <div class="text-muted" style="font-size:11px;">${ev(latest.name || "")}</div>
    </div>`;
}

function gravureForgeToolbarHtml(view) {
    if (!view || !view.enabled) return "";
    const ev = frappe.utils.escape_html;
    let html = `<div class="gravure-forge-bar" style="margin:6px 0 8px;">`;
    if (view.error) {
        html += `<div style="font-size:12px; color:#b91c1c; margin-bottom:6px;">Forge queue could not be read: ${ev(view.error)}</div>`;
    }
    if (!view.actions.length) {
        html += `<div class="text-muted" style="font-size:12px;">Forge is enabled, but no active Forge actions are configured in Gravure Settings.</div></div>`;
        return html;
    }
    const opts = view.actions.map(function (a) {
        const selected = a.code === view.selectedAction ? " selected" : "";
        return `<option value="${ev(a.code)}"${selected}>${ev(a.label)}</option>`;
    }).join("");
    html += `<div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <span style="font-weight:600; font-size:12.5px;">Forge</span>
        <select class="form-control input-sm gravure-forge-action" style="width:auto; min-width:170px;"${view.busy ? " disabled" : ""}>
            <option value="">Choose action…</option>${opts}
        </select>
        <button class="btn btn-sm btn-primary gravure-forge-run" disabled>${view.busy ? "Queueing…" : "Forge selected"}</button>
        <span class="gravure-forge-hint text-muted" style="font-size:12px;"></span>
    </div></div>`;
    return html;
}

// ---------------------------------------------------------------------------
// Forge loading, polling and actions
// ---------------------------------------------------------------------------

function gravureForgeServerCall(method, args) {
    return new Promise(function (resolve, reject) {
        frappe.call({
            method: method,
            args: args,
            callback: function (r) { resolve(r && r.message); },
            error: function (xhr) { reject(new Error(gravureForgeErrorText(xhr))); },
        });
    });
}

function gravureForgeErrorText(err) {
    if (!err) return "ERP request failed";
    if (typeof err === "string") return err.slice(0, 400);
    if (err.responseJSON) {
        const j = err.responseJSON;
        let msg = "";
        if (j._server_messages) {
            try {
                msg = JSON.parse(j._server_messages).map(function (m) {
                    try { return JSON.parse(m).message || m; } catch (e) { return m; }
                }).join(" | ");
            } catch (e) { msg = ""; }
        }
        return String(msg || j.exception || j.exc || j.message || "ERP request failed").slice(0, 400);
    }
    if (err.xhr) return gravureForgeErrorText(err.xhr);
    if (err.message) return String(err.message).slice(0, 400);
    return "ERP request failed";
}

function gravureForgeShowErrors(title, errors) {
    if (!errors || !errors.length) return;
    const ev = frappe.utils.escape_html;
    frappe.msgprint({
        title: ev(title),
        indicator: "red",
        message: errors.map(function (e) { return "• " + ev(String(e)); }).join("<br>"),
    });
}

function gravureForgeListPassesArgs(frm) {
    return {
        doctype: "Forge Pass",
        fields: GRAVURE_FORGE_PASS_FIELDS,
        filters: [["Forge Pass", "job", "=", frm.doc.name]],
        order_by: "creation desc",
        limit_page_length: 200,
    };
}

function gravureForgeLoadPasses(frm, settings, done) {
    const forge = gravureForgeState(frm);
    const wasEnabled = forge.enabled;
    forge.enabled = gravureForgeTruthy(settings.forge_enabled);
    forge.station = String(settings.forge_station || "Forge").trim() || "Forge";
    forge.actions = gravureForgeParseActions(settings.forge_actions);
    if (!forge.actions.some(function (a) { return a.code === forge.selectedAction; })) {
        forge.selectedAction = "";
    }
    if (!forge.enabled) {
        forge.passes = [];
        forge.passesByRow = {};
        forge.passSig = "";
        forge.error = "";
        forge.loaded = true;
        if (wasEnabled !== forge.enabled) forge.selected.clear();
        if (done) done();
        return;
    }
    frappe.call({
        method: "frappe.client.get_list",
        args: gravureForgeListPassesArgs(frm),
        callback: function (r) {
            forge.passes = gravureForgeSortPasses((r && r.message) || []);
            forge.passesByRow = gravureForgeGroupPasses(forge.passes);
            forge.passSig = gravureForgePassSignature(forge.passes);
            forge.error = "";
            forge.loaded = true;
            if (done) done();
        },
        error: function (xhr) {
            forge.error = gravureForgeErrorText(xhr);
            forge.loaded = true;
            if (done) done();
        },
    });
}

function gravureForgeRefresh(frm) {
    return new Promise(function (resolve) {
        const forge = gravureForgeState(frm);
        frappe.call({
            method: "frappe.client.get",
            args: { doctype: "Gravure Settings", name: "Gravure Settings" },
            callback: function (r) {
                const settings = (r && r.message) || {};
                forge.smbRoot = String(settings.nas_smb_root || "").trim();
                gravureForgeLoadPasses(frm, settings, function () {
                    drawFileTables(frm, forge.smbRoot);
                    resolve();
                });
            },
            error: function () {
                drawFileTables(frm, forge.smbRoot || "");
                resolve();
            },
        });
    });
}

function gravureForgeInsertPass(frm, row, action) {
    const doc = {
        doctype: "Forge Pass",
        job: frm.doc.name,
        source_file: String(row.name || ""),
        source_filename: String(row.filename || ""),
        source_path: String(row.full_path || ""),
        source_sha256: String(row.sha256 || ""),
        source_size: (row.size === null || row.size === undefined) ? "" : String(row.size),
        action_code: String(action.code || ""),
        action_label: String(action.label || action.code || ""),
        requested_by: (frappe.session && frappe.session.user) || "",
        status: "Queued",
    };
    return gravureForgeServerCall("frappe.client.insert", { doc: doc });
}

async function gravureForgeRunSelected(frm) {
    const forge = gravureForgeState(frm);
    if (forge.busy) return;
    const action = (forge.actions || []).find(function (a) {
        return a.code === forge.selectedAction;
    });
    if (!action) {
        frappe.show_alert({ message: "Choose a Forge action first.", indicator: "orange" });
        return;
    }
    const view = gravureForgeView(frm);
    const rows = (frm.doc.files || []).filter(function (f) {
        return forge.selected.has(String(f.name));
    });
    if (!rows.length) {
        frappe.show_alert({ message: "Tick one or more files to forge.", indicator: "orange" });
        return;
    }
    const errors = [];
    const queue = [];
    rows.forEach(function (row) {
        const group = view.byRow[row.name];
        if (group && group.active) {
            errors.push(`${row.filename}: a Forge pass (${group.active.name}) is already ${group.active.status}`);
            return;
        }
        if (!gravureForgeRowEligible(row, view)) {
            errors.push(`${row.filename}: this file cannot be forged (state, path or fingerprint missing)`);
            return;
        }
        queue.push(row);
    });
    if (!queue.length) {
        gravureForgeShowErrors("Forge", errors);
        return;
    }
    forge.busy = true;
    gravureForgeUpdateBar(frm);
    let created = 0;
    for (const row of queue) {
        try {
            await gravureForgeInsertPass(frm, row, action);
            created++;
            forge.selected.delete(String(row.name));
        } catch (err) {
            errors.push(`${row.filename}: ${gravureForgeErrorText(err)}`);
        }
    }
    forge.busy = false;
    await gravureForgeRefresh(frm);
    if (created) {
        frappe.show_alert({
            message: `Forge queued ${created} file${created === 1 ? "" : "s"}.`,
            indicator: "green",
        });
    }
    if (errors.length) gravureForgeShowErrors("Forge could not queue some files", errors);
}

async function gravureForgeRetry(frm, passName) {
    const forge = gravureForgeState(frm);
    if (forge.busy) return;
    const failed = (forge.passes || []).find(function (p) { return String(p.name) === String(passName); });
    if (!failed) {
        frappe.show_alert({ message: "That Forge pass is no longer on this job; refresh the page.", indicator: "orange" });
        return;
    }
    if (!GRAVURE_FORGE_RETRYABLE.includes(String(failed.status || ""))) {
        gravureForgeRefresh(frm);
        return;
    }
    const view = gravureForgeView(frm);
    const row = (frm.doc.files || []).find(function (f) {
        return String(f.name) === String(failed.source_file);
    });
    if (!row) {
        frappe.msgprint({
            title: "Forge retry",
            indicator: "red",
            message: "The source file row is no longer on this job.",
        });
        return;
    }
    const group = view.byRow[row.name];
    if (group && group.active) {
        frappe.show_alert({ message: "A Forge pass is already running for this file.", indicator: "orange" });
        return;
    }
    if (!gravureForgeRowEligible(row, view)) {
        frappe.msgprint({
            title: "Forge retry",
            indicator: "red",
            message: "This file can no longer be forged (its state, path or fingerprint changed).",
        });
        return;
    }
    const code = String(failed.action_code || "").trim().toLowerCase();
    const action = (forge.actions || []).find(function (a) { return a.code === code; });
    if (!action) {
        frappe.msgprint({
            title: "Forge retry",
            indicator: "red",
            message: "The Forge action for this pass is no longer active in Gravure Settings.",
        });
        return;
    }
    forge.busy = true;
    gravureForgeUpdateBar(frm);
    try {
        await gravureForgeInsertPass(frm, row, action);
        frappe.show_alert({ message: "Forge retry queued.", indicator: "green" });
    } catch (err) {
        gravureForgeShowErrors("Forge retry failed", [gravureForgeErrorText(err)]);
    }
    forge.busy = false;
    await gravureForgeRefresh(frm);
}

function gravureForgeUpdateBar(frm) {
    const field = frm.fields_dict.files_kreativ;
    if (!field || !field.$wrapper) return;
    const $w = field.$wrapper;
    const forge = gravureForgeState(frm);
    if (!forge.enabled) return;
    const $run = $w.find(".gravure-forge-run");
    if (!$run.length) return;
    let picked = 0;
    $w.find(".gravure-forge-pick:checked").each(function () {
        const name = String($(this).attr("data-row") || "");
        if (!this.disabled && forge.selected.has(name)) picked++;
    });
    const hasAction = !!forge.selectedAction && forge.actions.some(function (a) {
        return a.code === forge.selectedAction;
    });
    const canRun = !forge.busy && !forge.error && hasAction && picked > 0;
    $run.prop("disabled", !canRun).text(forge.busy ? "Queueing…" : "Forge selected");
    $w.find(".gravure-forge-action").prop("disabled", !!forge.busy);
    const $hint = $w.find(".gravure-forge-hint");
    if (!$hint.length) return;
    if (forge.busy) $hint.text("Queueing…");
    else if (!hasAction) $hint.text("Choose an action, then tick files.");
    else if (!picked) $hint.text("Tick one or more files to forge.");
    else $hint.text(picked + " file" + (picked === 1 ? "" : "s") + " selected");
}

function gravureForgeIsCurrent(frm) {
    return !window.cur_frm || window.cur_frm === frm;
}

function gravureForgeStartTimers(frm) {
    gravureForgeStopTimers();
    window.__gravureForgePollTimer = setInterval(function () {
        if (!gravureForgeIsCurrent(frm) || frm.is_new()) return;
        gravureForgePollPasses(frm);
    }, 5000);
    window.__gravureForgeTickTimer = setInterval(function () {
        if (!gravureForgeIsCurrent(frm) || frm.is_new()) return;
        gravureForgeTickElapsed(frm);
    }, 1000);
}

function gravureForgeStopTimers() {
    if (window.__gravureForgePollTimer) {
        clearInterval(window.__gravureForgePollTimer);
        window.__gravureForgePollTimer = null;
    }
    if (window.__gravureForgeTickTimer) {
        clearInterval(window.__gravureForgeTickTimer);
        window.__gravureForgeTickTimer = null;
    }
}

function gravureForgePollPasses(frm) {
    const forge = gravureForgeState(frm);
    if (!forge.enabled || forge.polling || forge.busy) return;
    forge.polling = true;
    frappe.call({
        method: "frappe.client.get_list",
        args: gravureForgeListPassesArgs(frm),
        callback: function (r) {
            forge.polling = false;
            const passes = gravureForgeSortPasses((r && r.message) || []);
            const sig = gravureForgePassSignature(passes);
            if (sig === forge.passSig) return;
            forge.passes = passes;
            forge.passesByRow = gravureForgeGroupPasses(passes);
            forge.passSig = sig;
            forge.error = "";
            // A Done pass already has its output row on the job; pull it in
            // once. If the form has unsaved edits, leave that to auto-refresh.
            const files = frm.doc.files || [];
            const justDone = passes.find(function (p) {
                return p.status === "Done" && p.output_row
                    && !files.some(function (f) { return String(f.name) === String(p.output_row); })
                    && !forge.reloaded.has(String(p.name));
            });
            if (justDone) {
                forge.reloaded.add(String(justDone.name));
                const dirty = typeof frm.is_dirty === "function" ? frm.is_dirty() : false;
                if (!dirty) {
                    frm.reload_doc();
                    return;
                }
            }
            drawFileTables(frm, forge.smbRoot || "");
        },
        error: function () {
            forge.polling = false;
        },
    });
}

function gravureForgeTickElapsed(frm) {
    const field = frm.fields_dict.files_kreativ;
    if (!field || !field.$wrapper) return;
    field.$wrapper.find(".gravure-forge-elapsed").each(function () {
        const since = String($(this).attr("data-since") || "");
        const text = gravureForgeElapsed(since);
        if (text) $(this).text(text);
    });
}

function gravureForgePruneSelection(frm, rows) {
    const forge = gravureForgeState(frm);
    if (!forge.enabled) {
        forge.selected.clear();
        return;
    }
    const view = gravureForgeView(frm);
    const ok = new Set();
    (rows || []).forEach(function (row) {
        if (gravureForgeRowEligible(row, view)) ok.add(String(row.name));
    });
    Array.from(forge.selected).forEach(function (name) {
        if (!ok.has(String(name))) forge.selected.delete(name);
    });
}

function gravureForgeBindEvents(frm, $wrapper) {
    $wrapper.off("change.gravureForgePick", ".gravure-forge-pick")
        .on("change.gravureForgePick", ".gravure-forge-pick", function () {
            const forge = gravureForgeState(frm);
            const name = String($(this).attr("data-row") || "");
            if (!name) return;
            if (this.checked) forge.selected.add(name);
            else forge.selected.delete(name);
            gravureForgeUpdateBar(frm);
        });
    $wrapper.off("change.gravureForgeAction", ".gravure-forge-action")
        .on("change.gravureForgeAction", ".gravure-forge-action", function () {
            const forge = gravureForgeState(frm);
            forge.selectedAction = String($(this).val() || "");
            gravureForgeUpdateBar(frm);
        });
    $wrapper.off("click.gravureForgeRun", ".gravure-forge-run")
        .on("click.gravureForgeRun", ".gravure-forge-run", function () {
            gravureForgeRunSelected(frm);
        });
    $wrapper.off("click.gravureForgeRetry", ".gravure-forge-retry")
        .on("click.gravureForgeRetry", ".gravure-forge-retry", function () {
            gravureForgeRetry(frm, String($(this).attr("data-pass") || ""));
        });
}

// ---------------------------------------------------------------------------
// Files tables rendering
// ---------------------------------------------------------------------------

function renderAllFileTables(frm) {
    const forge = gravureForgeState(frm);
    frappe.call({
        method: "frappe.client.get",
        args: { doctype: "Gravure Settings", name: "Gravure Settings" },
        callback: function (r) {
            const settings = (r && r.message) || {};
            forge.smbRoot = String(settings.nas_smb_root || "").trim();
            gravureForgeLoadPasses(frm, settings, function () {
                drawFileTables(frm, forge.smbRoot);
            });
        },
        error: function () {
            // Tables still render; the Open folder button and Forge controls stay hidden.
            forge.enabled = false;
            forge.passes = [];
            forge.passesByRow = {};
            drawFileTables(frm, "");
        },
    });
}

function drawFileTables(frm, nasSmbRoot) {
    if (frm.is_new()) return;
    const files = frm.doc.files || [];
    const known = GRAVURE_FOLDER_TABLES.map(t => t.subfolder);

    GRAVURE_FOLDER_TABLES.forEach(t => {
        const rows = files.filter(f =>
            String(f.subfolder || "").trim() === t.subfolder);
        const isKreativ = t.subfolder === "Kreativ Files";
        if (isKreativ) gravureForgePruneSelection(frm, rows);
        renderFolderTable(frm, t.field, t.title, rows,
            frm.doc.job_folder, t.subfolder, nasSmbRoot, false,
            isKreativ ? gravureForgeView(frm) : null);
    });

    const unfiled = files.filter(f =>
        !known.includes(String(f.subfolder || "").trim()));
    renderFolderTable(frm, "files_unfiled", "Unfiled — unknown sub-folder", unfiled,
        frm.doc.job_folder, "", nasSmbRoot, true, null);

    const hasUnfiled = unfiled.length > 0;
    if (frm.fields_dict.sb_f_unfiled) {
        frm.set_df_property("sb_f_unfiled", "hidden", hasUnfiled ? 0 : 1);
        frm.set_df_property("files_unfiled", "hidden", hasUnfiled ? 0 : 1);
    }
}

function renderFolderTable(frm, fieldname, title, rows, jobFolder, subfolder,
                           nasSmbRoot, isWarning, forgeView) {
    const field = frm.fields_dict[fieldname];
    if (!field) return;

    const ev = frappe.utils.escape_html;
    const current = rows.filter(f => f.state !== "Superseded")
        .sort(sortNewestFirst);
    const history = rows.filter(f => f.state === "Superseded")
        .sort(sortNewestFirst);

    const openBtn = openFolderButtonHtml(jobFolder, subfolder, nasSmbRoot);
    const toolbar = gravureForgeToolbarHtml(forgeView);

    let html = `
<div class="gravure-folder-table" style="margin-bottom:14px; padding:10px 12px;
     background:#fff; border:1px solid #e4e7eb; border-radius:6px;">
  <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:6px;">
    <span style="font-weight:600; font-size:13px; color:${isWarning ? "#b91c1c" : "#2c3e50"};">
      ${ev(title)}
    </span>
    <span class="text-muted" style="font-size:12px;">
      ${current.length} file${current.length === 1 ? "" : "s"}
    </span>
    ${openBtn}
  </div>
  ${toolbar}`;

    if (isWarning && rows.length) {
        html += `<div style="font-size:12px; color:#b91c1c; margin-bottom:6px;">
          These rows do not belong to any known NAS folder. Check them before
          assuming anything about where the file is.
        </div>`;
    }

    html += tableHtml(current, forgeView);

    if (history.length) {
        html += `
  <details style="margin-top:6px;">
    <summary style="cursor:pointer; font-size:12px; color:#6b7280;">
      Show history (${history.length}) — replaced by a later upload, old bytes not kept
    </summary>
    <div style="margin-top:6px;">${tableHtml(history, null)}</div>
  </details>`;
    }

    html += `</div>`;

    const $wrapper = field.$wrapper;
    $wrapper.html(html);
    $wrapper.off("click.gravureOpen").on("click.gravureOpen", ".gravure-open-folder", function () {
        const uri = $(this).data("uri");
        if (uri) window.location.href = uri;
    });
    if (forgeView && forgeView.enabled) {
        gravureForgeBindEvents(frm, $wrapper);
        gravureForgeUpdateBar(frm);
    }
}

function openFolderButtonHtml(jobFolder, subfolder, nasSmbRoot) {
    if (!jobFolder || !subfolder || !nasSmbRoot) return "";
    const full = String(jobFolder).replace(/\\/g, "/").replace(/\/+$/, "") + "/" + subfolder;
    const m = full.match(/KGAUTOMATION\/(.*)$/i);
    if (!m) return "";
    const relative = m[1];
    const uri = "gravure:" + encodeURI(relative);
    return `<button class="btn btn-xs btn-secondary gravure-open-folder"
        data-uri="${frappe.utils.escape_html(uri)}"
        title="Opens ${frappe.utils.escape_html(relative)} in Explorer">
        📁 Open folder</button>`;
}

function tableHtml(list, forgeView) {
    const ev = frappe.utils.escape_html;
    if (!list.length) {
        return `<div class="text-muted" style="font-size:12px; padding:4px 0;">No files.</div>`;
    }
    const withForge = !!(forgeView && forgeView.enabled);
    if (!withForge) {
        const body = list.map(f => `<tr>
      <td style="word-break:break-all;">${ev(f.filename || "")}</td>
      <td>${ev(f.state || "")}</td>
      <td style="white-space:nowrap;">${ev(formatBytes(f.size))}</td>
      <td>${ev(f.uploaded_by || "")}</td>
      <td style="white-space:nowrap;">${ev(f.uploaded_on || "")}</td>
      <td style="font-size:12px; color:${f.error ? "#b91c1c" : "#6b7280"};">
        ${ev(f.error || f.note || "")}</td>
    </tr>`).join("");
        return `<table class="table table-bordered" style="font-size:12.5px; margin-bottom:0;">
  <thead><tr>
    <th>File name</th><th>State</th><th>Size</th>
    <th>Uploaded by</th><th>Uploaded on</th><th>Note / error</th>
  </tr></thead>
  <tbody>${body}</tbody>
</table>`;
    }
    const body = list.map(function (f) {
        const name = String(f.name || "");
        const eligible = gravureForgeRowEligible(f, forgeView);
        const group = forgeView.byRow[name];
        const active = group && group.active;
        const checked = eligible && forgeView.selected.has(name) ? " checked" : "";
        const disabled = eligible ? "" : " disabled";
        let why = "";
        if (!eligible) {
            why = active
                ? `Forge pass ${active.status} is already running for this file`
                : "This file cannot be forged (state, path or fingerprint missing)";
        }
        return `<tr>
      <td style="width:26px; text-align:center; vertical-align:middle;">
        <input type="checkbox" class="gravure-forge-pick" data-row="${ev(name)}"${checked}${disabled} title="${ev(why)}">
      </td>
      <td style="word-break:break-all;">${ev(f.filename || "")}</td>
      <td>${ev(f.state || "")}</td>
      <td style="white-space:nowrap;">${ev(formatBytes(f.size))}</td>
      <td>${ev(f.uploaded_by || "")}</td>
      <td style="white-space:nowrap;">${ev(f.uploaded_on || "")}</td>
      <td style="min-width:170px;">${gravureForgeStatusHtml(f, forgeView)}</td>
      <td style="font-size:12px; color:${f.error ? "#b91c1c" : "#6b7280"};">
        ${ev(f.error || f.note || "")}</td>
    </tr>`;
    }).join("");
    return `<table class="table table-bordered gravure-forge-table" style="font-size:12.5px; margin-bottom:0;">
  <thead><tr>
    <th></th><th>File name</th><th>State</th><th>Size</th>
    <th>Uploaded by</th><th>Uploaded on</th><th>Forge</th><th>Note / error</th>
  </tr></thead>
  <tbody>${body}</tbody>
</table>`;
}

function sortNewestFirst(a, b) {
    const ka = `${a.uploaded_on || ""}|${a.filename || ""}`;
    const kb = `${b.uploaded_on || ""}|${b.filename || ""}`;
    return kb.localeCompare(ka);
}

function formatBytes(size) {
    if (size === null || size === undefined || size === "") return "";
    const n = Number(size);
    if (!isFinite(n) || n < 0) return "";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
}
