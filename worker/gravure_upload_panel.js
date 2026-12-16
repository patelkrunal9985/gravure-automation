/**
 * Gravure Job — Artwork Upload Panel (Client Script)
 *
 * Renders inside the HTML field 'files_upload_panel' on the Files tab.
 * Only visible when:
 *   - Gravure Settings.file_upload_enabled is on
 *   - job_folder is already set (folders exist on the NAS)
 *
 * Actions:
 *   - Dropzone + file picker → uploads to ERPNext (private)
 *   - Creates a Gravure File child row with state='Pending', erp_file=<File name>
 *   - Worker picks it up, copies to NAS, verifies SHA-256, deletes ERP copy
 *
 * 'Open folder' links use the custom `gravure:` protocol handled by
 * the Windows registry file (gravure-open-folder.reg).
 */

frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        if (frm.is_new()) return;

        // Fetch settings needed for the panel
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

async function renderUploadPanel($panel, frm, settings, jobFolder) {
    const nasSmbRoot = (settings?.nas_smb_root || "").trim();
    const hasUnc = nasSmbRoot.length > 0;

    // Known roles -> fixed subfolders (must match worker.ROLE_SUBFOLDER).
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

    // Build the display path (full NAS path for humans) and the relative path (for URI/UNC)
    function buildPaths(role) {
        const sub = ROLE_SUBFOLDER[role];
        if (!jobFolder) return { display: "", relative: "" };
        const full = jobFolder.replace(/\\/g, "/").replace(/\/+$/, "") + "/" + sub;
        // Relative part after KGAUTOMATION/ for gravure: URI and UNC
        const relative = full.replace(/^.*?KGAUTOMATION\//i, "");
        return { display: full, relative };
    }

    // Generate a gravure: URI for the folder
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
      📁 Open folder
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
      PDF · AI · CDR · ZIP · JPG · PNG — any size, no limit on this site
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

    // Guard to prevent double-firing from drop + change events
    let isUploading = false;

    $drop.on("click", () => $input.trigger("click"));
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

        $prog.html(`<div class="text-muted" style="font-size:12.5px;">Uploading ${fileList.length} file(s) as <b>${frappe.utils.escape_html(role)}</b>…</div>`);

        try {
            await uploadFiles(fileList, role, frm, ROLE_SUBFOLDER);
            $prog.html(`<div style="color:#166534; background:#ecfdf5; border:1px solid #a7f3d0; padding:8px 12px; border-radius:6px; font-size:12.5px;">
                ✓ ${fileList.length} file(s) uploaded. The worker will copy them to the NAS within ~15 seconds.
              </div>`);
            setTimeout(() => $prog.fadeOut(), 5000);
        } catch (err) {
            console.error(err);
            $prog.html(`<div style="color:#b91c1c; background:#fef2f2; border:1px solid #fecaca; padding:8px 12px; border-radius:6px; font-size:12.5px;">
                ✗ Upload failed: ${err.message || err}
              </div>`);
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

// Upload via direct FormData POST to /api/method/upload_file (private)
async function uploadFiles(fileList, role, frm, roleSubfolderMap) {
    const uploaded = [];
    for (const file of fileList) {
        const formData = new FormData();
        formData.append("file", file);
        formData.append("is_private", "1");
        formData.append("folder", "Home/Attachments");
        formData.append("doctype", "Gravure Job");
        formData.append("docname", frm.doc.name);

        const resp = await fetch("/api/method/upload_file", {
            method: "POST",
            body: formData,
            headers: {
                "X-Frappe-CSRF-Token": frappe.csrf_token,
            },
        });

        if (!resp.ok) {
            throw new Error(`Upload failed: HTTP ${resp.status}`);
        }

        const result = await resp.json();
        const f = result.message || result.data || {};
        uploaded.push({
            name: f.name,
            file_name: f.file_name || file.name,
            file_url: f.file_url,
            file_size: f.file_size || file.size,
            content_hash: f.content_hash || "",
        });
    }

    // Create Gravure File rows for each uploaded file
    for (const f of uploaded) {
        await frappe.call({
            method: "frappe.client.insert",
            args: {
                doc: {
                    doctype: "Gravure File",
                    parenttype: "Gravure Job",
                    parent: frm.doc.name,
                    parentfield: "files",
                    filename: f.file_name,
                    role: role,
                    state: "Pending",
                    size: f.file_size,
                    sha256: f.content_hash || "",
                    erp_file: f.name,
                    uploaded_by: frappe.session.user,
                    uploaded_on: frappe.datetime.now_datetime(),
                    attempts: 0,
                    subfolder: roleSubfolderMap[role],
                },
            },
        });
    }

    frm.reload_doc();
}