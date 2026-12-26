/**
 * Gravure Job — Artwork Upload Panel (Client Script)
 *
 * Direct-to-NAS upload over Tailscale (no ERP copy, no worker download):
 *
 *   1. Renders inside the HTML field 'files_upload_panel' on the Files tab.
 *      Only visible when Gravure Settings.file_upload_enabled is on and
 *      job_folder is already set (folders exist on the NAS).
 *   2. On drop / file pick the panel inserts a Gravure File row with
 *      state='Pending' and a one-time ticket in `note`
 *      ("gravure-upload-v1|<nonce>|<unix expiry>"). Only a logged-in ERP user
 *      with permission can create that row.
 *   3. The browser streams the file straight to the upload service on the NAS
 *      (https://<nas>.<tailnet>.ts.net/upload) with XHR progress. The service
 *      validates the ticket with ERP, writes the file atomically into the job
 *      subfolder, verifies SHA-256, and marks the row Received.
 *
 * 'Open folder' links use the custom `gravure:` protocol handled by the
 * Windows folder opener installer (gravure-open-folder-installer.bat).
 */

// Replaced at deploy time by scripts/create_upload_client_script.py from the
// GRAVURE_UPLOAD_URL environment variable (e.g. https://gravure-nas.tailxxxx.ts.net).
var GRAVURE_UPLOAD_URL = "https://win-ae2011.tail56b62b.ts.net:8443";

// One-time health probe before opening an upload ticket. Doing this straight
// from the drop/click gesture lets the browser show its Local Network Access
// prompt while user activation is fresh, and avoids leaving a Failed ticket
// row when the endpoint is unreachable.
let gravureEndpointProbe = null;

frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        if (frm.is_new()) return;

        // Fetch settings needed by the panel
        frappe.call({
            method: "frappe.client.get_value",
            args: {
                doctype: "Gravure Settings",
                name: "Gravure Settings",
                fieldname: ["file_upload_enabled", "nas_smb_root"],
            },
            callback: function (r) {
                if (!r.message?.file_upload_enabled) return;
                const jobFolder = frm.doc.job_folder;
                if (!jobFolder) return;

                // Render once per refresh
                const $panel = $(frm.get_field("files_upload_panel").$wrapper).empty();
                renderUploadPanel($panel, frm, r.message, jobFolder);
            },
        });
    },
});

function gravureCall(method, args) {
    return new Promise((resolve, reject) => {
        frappe.call({
            method: method,
            args: args,
            callback: (r) => resolve(r && r.message),
            error: (xhr) => {
                let msg = "ERP request failed";
                try {
                    const j = xhr && xhr.responseJSON;
                    if (j) {
                        const sm = j._server_messages
                            ? JSON.parse(j._server_messages).map((m) => {
                                try { return JSON.parse(m).message || m; } catch (e) { return m; }
                            }).join(" | ")
                            : "";
                        msg = sm || j.exception || j.exc || msg;
                    }
                } catch (e) { /* keep default */ }
                reject(new Error(String(msg).slice(0, 400)));
            },
        });
    });
}

function gravureRandomHex(bytes) {
    const arr = new Uint8Array(bytes);
    if (window.crypto && window.crypto.getRandomValues) {
        window.crypto.getRandomValues(arr);
    } else {
        for (let i = 0; i < arr.length; i++) arr[i] = Math.floor(Math.random() * 256);
    }
    return Array.from(arr, (b) => b.toString(16).padStart(2, "0")).join("");
}

function gravureFmtBytes(n) {
    const v = Number(n || 0);
    if (v < 1024) return v + " B";
    if (v < 1024 * 1024) return (v / 1024).toFixed(1) + " KB";
    return (v / (1024 * 1024)).toFixed(2) + " MB";
}

function gravureProbeEndpoint() {
    if (!/^https:\/\//.test(GRAVURE_UPLOAD_URL || "")) {
        return Promise.reject(new Error("Upload endpoint is not configured (GRAVURE_UPLOAD_URL=" +
            JSON.stringify(GRAVURE_UPLOAD_URL) + ")."));
    }
    if (!gravureEndpointProbe) {
        const url = GRAVURE_UPLOAD_URL.replace(/\/+$/, "") + "/health";
        gravureEndpointProbe = fetch(url, { mode: "cors", cache: "no-store" })
            .then((resp) => {
                if (!resp.ok) throw new Error(`health check returned HTTP ${resp.status}`);
                return resp.json();
            })
            .catch((err) => {
                gravureEndpointProbe = null;
                const detail = (err && err.message) ? err.message : String(err);
                throw new Error("Cannot reach the upload endpoint. Check that Tailscale is " +
                    "connected and that this browser allows Local network access for this ERP " +
                    `site, then try again. (${detail})`);
            });
    }
    return gravureEndpointProbe;
}

async function renderUploadPanel($panel, frm, settings, jobFolder) {
    const nasSmbRoot = (settings?.nas_smb_root || "").trim();
    const hasUnc = nasSmbRoot.length > 0;

    // Known roles -> fixed subfolders (must match worker/server ROLE_SUBFOLDER).
    // 'Artpro JPG' is the role name; its folder keeps the existing NAS name
    // 'Artpro Approved' (role mapped to folder, folder not renamed).
    const ROLE_SUBFOLDER = {
        "Customer": "Customer Files",
        "Kreativ": "Kreativ Files",
        "JPG": "JPG",
        "Artpro JPG": "Artpro Approved",
    };

    const roles = Object.keys(ROLE_SUBFOLDER);
    const currentRole = roles[0];

    function buildPaths(role) {
        const sub = ROLE_SUBFOLDER[role];
        if (!jobFolder) return { display: "", relative: "" };
        const full = jobFolder.replace(/\\/g, "/").replace(/\/+$/, "") + "/" + sub;
        const relative = full.replace(/^.*?KGAUTOMATION\//i, "");
        return { display: full, relative };
    }

    function gravureUri(relative) {
        return "gravure:" + encodeURI(relative);
    }

    const initial = buildPaths(currentRole);
    const displayPath = initial.display;
    const relativePath = initial.relative;
    const uncPath = hasUnc && relativePath
        ? nasSmbRoot.replace(/\\+$/, "") + "\\" + relativePath.replace(/\//g, "\\")
        : "";
    const gravureLink = relativePath ? gravureUri(relativePath) : "";

    $panel.html(`
<div class="gravure-upload-panel" style="margin-bottom:16px; padding:16px;
     background:#fafbfc; border:1px solid #e4e7eb; border-radius:8px; font-size:13px;">
  <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:12px;">
    <span style="font-weight:600; color:#2c3e50;">Files land in</span>
    <code style="flex:1; min-width:280px; background:#fff; padding:6px 10px;
         border:1px solid #d1d5db; border-radius:6px; font-size:12.5px;
         font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
         word-break:break-all;">${displayPath}</code>
    ${hasUnc ? `
    <button class="btn btn-sm btn-secondary open-folder-btn"
            data-uri="${gravureLink}"
            data-unc="${uncPath}"
            style="white-space:nowrap;"
            title="Opens the folder in Explorer (requires the gravure: protocol handler)">
      📂 Open folder
    </button>
    ` : `
    <span class="text-muted" style="font-size:12px;">
      Set <b>NAS root as Windows sees it</b> in Gravure Settings to enable the folder button.
    </span>
    `}
  </div>

  <div style="display:flex; gap:12px; align-items:flex-end; flex-wrap:wrap; margin-bottom:12px;">
    <div>
      <label style="display:block; font-size:11px; font-weight:600; color:#6b7280;
           text-transform:uppercase; letter-spacing:.05em; margin-bottom:4px;">
        Upload as
      </label>
      <select class="form-control role-select" style="width:220px; font-size:13px;">
        ${roles.map(r => `<option value="${r}" ${r===currentRole?"selected":""}>${r}</option>`).join("")}
      </select>
    </div>
  </div>

  <div class="dropzone"
       style="border:2px dashed #cbd5e1; border-radius:8px; background:#fefefe;
            padding:24px; text-align:center; cursor:pointer; transition:border-color .15s, background .15s;"
       title="Drag files here, or click to browse">
    <div style="font-size:14px; font-weight:600; color:#374151; margin-bottom:4px;">
      Drop artwork here, or click to browse
    </div>
    <div style="font-size:12px; color:#9ca3af;">
      PDF · AI · CDR · ZIP · JPG · PNG — up to 1000 MB, straight to the NAS
    </div>
    <input type="file" id="gravure-file-input" multiple
           style="display:none;"
           accept=".pdf,.ai,.cdr,.zip,.jpg,.jpeg,.png,.tif,.tiff,.eps,.psd">
  </div>

  <div id="gravure-upload-progress" style="margin-top:12px; display:none;"></div>
</div>
`);

    // Role change updates display path
    $panel.find(".role-select").on("change", function () {
        const role = $(this).val();
        const paths = buildPaths(role);
        $panel.find("code").text(paths.display);
        if (hasUnc && paths.relative) {
            const newUnc = nasSmbRoot.replace(/\\+$/, "") + "\\" + paths.relative.replace(/\//g, "\\");
            const newUri = gravureUri(paths.relative);
            $panel.find(".open-folder-btn")
                .data("uri", newUri)
                .data("unc", newUnc);
        }
    });

    // Dropzone
    const $drop = $panel.find(".dropzone");
    const $input = $panel.find("#gravure-file-input");

    let isUploading = false;

    $drop.on("click", (e) => {
        // The file input lives inside the dropzone; its click bubbles up here.
        // Ignore bubbled input clicks to avoid infinite trigger recursion.
        if ($(e.target).closest("#gravure-file-input").length) return;
        $input.trigger("click");
    });
    $input.on("click", (e) => e.stopPropagation());
    $drop.on("dragover dragenter", (e) => {
        e.preventDefault(); e.stopPropagation();
        $drop.css({ borderColor: "#2563eb", background: "#eff6ff" });
    });
    $drop.on("dragleave drop", (e) => {
        e.preventDefault(); e.stopPropagation();
        $drop.css({ borderColor: "#cbd5e1", background: "#fefefe" });
    });
    $drop.on("drop", (e) => {
        if (isUploading) return;
        const files = e.originalEvent.dataTransfer.files;
        if (files.length) {
            isUploading = true;
            handleFiles(files).finally(() => { isUploading = false; });
        }
    });
    $input.on("change", () => {
        if (isUploading) return;
        if ($input[0].files.length) {
            isUploading = true;
            handleFiles($input[0].files).finally(() => {
                isUploading = false;
                $input.val("");
            });
        }
    });

    async function handleFiles(fileList) {
        const role = $panel.find(".role-select").val();
        const subfolder = ROLE_SUBFOLDER[role];
        const $prog = $panel.find("#gravure-upload-progress").show().empty();

        // Same name in the same folder = the existing NAS file is replaced in
        // place and the old bytes are NOT kept. Ask before that happens.
        const existing = frm.doc.files || [];
        const replacements = [];
        for (const file of fileList) {
            for (const f of existing) {
                if ((f.subfolder || "") === subfolder &&
                    (f.filename || "").toLowerCase() === file.name.toLowerCase() &&
                    f.state !== "Superseded" && f.state !== "Failed") {
                    replacements.push({ filename: file.name, folder: subfolder });
                    break;
                }
            }
        }
        if (replacements.length) {
            const ok = await confirmOverwrite(replacements);
            if (!ok) {
                $prog.html(`<div class="text-muted" style="font-size:12.5px;">
                    Upload cancelled — nothing was replaced.</div>`);
                return;
            }
        }

        const list = Array.from(fileList);
        try {
            for (let i = 0; i < list.length; i++) {
                await uploadOne(list[i], role, subfolder, frm, $prog, i + 1, list.length);
            }
            $prog.html(`<div style="color:#166534; background:#ecfdf5; border:1px solid #a7f3d0; padding:8px 12px; border-radius:6px; font-size:12.5px;">
                ✓ ${list.length} file(s) uploaded to the NAS and verified (SHA-256).
              </div>`);
            setTimeout(() => $prog.fadeOut(), 5000);
        } catch (err) {
            console.error(err);
            $prog.html(`<div style="color:#b91c1c; background:#fef2f2; border:1px solid #fecaca; padding:8px 12px; border-radius:6px; font-size:12.5px;">
                ✗ Upload failed: ${frappe.utils.escape_html(err.message || String(err))}
              </div>`);
        } finally {
            frm.reload_doc();
        }
    }

    // Open folder via gravure: protocol
    $panel.on("click", ".open-folder-btn", function () {
        const uri = $(this).data("uri");
        if (uri) {
            window.location.href = uri;
        }
    });
}

async function uploadOne(file, role, subfolder, frm, $prog, index, total) {
    if (!/^https:\/\//.test(GRAVURE_UPLOAD_URL || "")) {
        throw new Error("Upload endpoint is not configured (GRAVURE_UPLOAD_URL=" +
            JSON.stringify(GRAVURE_UPLOAD_URL) + ").");
    }
    await gravureProbeEndpoint();
    const ev = frappe.utils.escape_html;
    const token = gravureRandomHex(16); // 32 lowercase hex chars
    const expires = Math.floor(Date.now() / 1000) + 900; // 15 minutes
    const ticketNote = `gravure-upload-v1|${token}|${expires}`;

    let rowName = null;
    try {
        const inserted = await gravureCall("frappe.client.insert", {
            doc: {
                doctype: "Gravure File",
                parenttype: "Gravure Job",
                parent: frm.doc.name,
                parentfield: "files",
                filename: file.name,
                role: role,
                state: "Pending",
                size: String(file.size),
                subfolder: subfolder,
                uploaded_by: frappe.session.user,
                uploaded_on: frappe.datetime.now_datetime(),
                attempts: 0,
                error: "",
                note: ticketNote,
            },
        });
        // frappe.client.insert on a child table returns the *parent* document
        // (Gravure Job) with the new row appended. Find our ticket row by its
        // unique note rather than treating the parent job name as the row id.
        const rows = inserted && Array.isArray(inserted.files) ? inserted.files : [];
        const ticketRow = rows.find((f) => f && String(f.note || "") === ticketNote)
            || rows.slice().reverse().find((f) =>
                f && f.state === "Pending" && f.filename === file.name
                && f.role === role && f.subfolder === subfolder);
        rowName = ticketRow && ticketRow.name;
        if (!rowName) throw new Error("ERP did not return a row id for the upload ticket");
    } catch (err) {
        throw new Error(`could not create upload ticket in ERP: ${err.message || err}`);
    }

    const $line = $(`
      <div class="gravure-upload-line" style="margin-bottom:6px;">
        <div style="font-size:12.5px; color:#374151;">
          <span class="text-muted">(${index}/${total})</span>
          <b>${ev(file.name)}</b>
          <span class="gravure-upload-text text-muted"></span>
        </div>
        <div style="height:6px; background:#e5e7eb; border-radius:3px; overflow:hidden; margin-top:4px;">
          <div class="gravure-upload-bar" style="height:100%; width:0%; background:#2563eb;"></div>
        </div>
      </div>`);
    $prog.append($line);
    const $text = $line.find(".gravure-upload-text");
    const $bar = $line.find(".gravure-upload-bar");

    const startedAt = Date.now();
    try {
        await xhrUpload(file, frm.doc.name, rowName, token, (loaded, totalBytes) => {
            const pct = totalBytes ? Math.min(100, Math.round((loaded / totalBytes) * 100)) : 0;
            const secs = Math.max(0.2, (Date.now() - startedAt) / 1000);
            const speed = loaded / secs;
            const eta = speed > 0 && totalBytes ? Math.max(0, Math.round((totalBytes - loaded) / speed)) : 0;
            $bar.css("width", pct + "%");
            $text.text(` — ${pct}% (${gravureFmtBytes(loaded)} / ${gravureFmtBytes(totalBytes)}, ` +
                       `${gravureFmtBytes(speed)}/s, ~${eta}s left)`);
        });
        $bar.css("width", "100%").css("background", "#16a34a");
        $text.text(" — uploaded and verified");
    } catch (err) {
        $bar.css("background", "#dc2626");
        $text.text(" — failed");
        const msg = String(err.message || err);
        // Best effort: mark the Pending ticket row Failed so the table shows it.
        try {
            await gravureCall("frappe.client.set_value", {
                doctype: "Gravure File",
                name: rowName,
                fieldname: { state: "Failed", error: msg.slice(0, 500) },
            });
        } catch (e) {
            console.warn("[Gravure] could not mark ticket row Failed:", e);
        }
        throw new Error(`${file.name}: ${msg}`);
    }
}

function xhrUpload(file, jobName, rowName, token, onProgress) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const url = GRAVURE_UPLOAD_URL.replace(/\/+$/, "") + "/upload";
        xhr.open("POST", url, true);
        xhr.setRequestHeader("Content-Type", "application/octet-stream");
        xhr.setRequestHeader("X-Gravure-Job", jobName);
        xhr.setRequestHeader("X-Gravure-Row", rowName);
        xhr.setRequestHeader("X-Gravure-Token", token);
        xhr.timeout = 0; // no client timeout: a 100 MB upload can take minutes
        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable && onProgress) onProgress(e.loaded, e.total);
        };
        xhr.onload = () => {
            let body = null;
            try { body = JSON.parse(xhr.responseText || "{}"); } catch (e) { /* ignore */ }
            if (xhr.status >= 200 && xhr.status < 300 && body && body.ok) {
                resolve(body);
            } else {
                const msg = (body && (body.error || body.message))
                    || `Upload failed: HTTP ${xhr.status}`;
                reject(new Error(msg));
            }
        };
        xhr.onerror = () => reject(new Error(
            "Cannot reach the upload endpoint — check Tailscale is connected and that " +
            "this browser allows Local network access for this ERP site."));
        xhr.ontimeout = () => reject(new Error("Upload timed out"));
        xhr.onabort = () => reject(new Error("Upload aborted"));
        xhr.send(file);
    });
}

// Ask before replacing existing files. Resolves true = go ahead.
function confirmOverwrite(replacements) {
    return new Promise((resolve) => {
        const items = replacements.map(r =>
            `<li><b>${frappe.utils.escape_html(r.filename)}</b> — ${frappe.utils.escape_html(r.folder)}</li>`
        ).join("");
        frappe.confirm(
            `<div><b>${replacements.length} existing file(s) will be replaced:</b>
               <ul style="margin:8px 0 0 18px;">${items}</ul></div>
             <div style="margin-top:8px; color:#b91c1c;">
               The file on the NAS is overwritten in place. The old copy is <b>not kept</b> —
               only its SHA-256, size and modified time are recorded in the audit trail.
             </div>`,
            () => resolve(true),
            () => resolve(false)
        );
    });
}
