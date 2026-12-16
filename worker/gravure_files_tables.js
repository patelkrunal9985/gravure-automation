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
 *
 * Display only — editing happens through the upload panel / the worker.
 */

const GRAVURE_FOLDER_TABLES = [
    { subfolder: "Customer Files",  field: "files_customer", title: "Customer Files" },
    { subfolder: "Kreativ Files",   field: "files_kreativ",  title: "Kreativ Files" },
    { subfolder: "JPG",             field: "files_jpg",      title: "JPG" },
    { subfolder: "Artpro Approved", field: "files_artpro",   title: "Artpro JPG — folder: Artpro Approved" },
];

frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        if (frm.is_new()) return;
        renderAllFileTables(frm);
    },
    files_add(frm) {
        renderAllFileTables(frm);
    },
    files_remove(frm) {
        renderAllFileTables(frm);
    },
});

function renderAllFileTables(frm) {
    frappe.call({
        method: "frappe.client.get_value",
        args: {
            doctype: "Gravure Settings",
            name: "Gravure Settings",
            fieldname: ["nas_smb_root"],
        },
        callback: function (r) {
            const nasSmbRoot = ((r.message && r.message.nas_smb_root) || "").trim();
            drawFileTables(frm, nasSmbRoot);
        },
        error: function () {
            // Tables still render; the Open folder button just stays hidden.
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
        renderFolderTable(frm, t.field, t.title, rows,
            frm.doc.job_folder, t.subfolder, nasSmbRoot);
    });

    const unfiled = files.filter(f =>
        !known.includes(String(f.subfolder || "").trim()));
    renderFolderTable(frm, "files_unfiled", "Unfiled — unknown sub-folder", unfiled,
        frm.doc.job_folder, "", nasSmbRoot, true);

    const hasUnfiled = unfiled.length > 0;
    if (frm.fields_dict.sb_f_unfiled) {
        frm.set_df_property("sb_f_unfiled", "hidden", hasUnfiled ? 0 : 1);
        frm.set_df_property("files_unfiled", "hidden", hasUnfiled ? 0 : 1);
    }
}

function renderFolderTable(frm, fieldname, title, rows, jobFolder, subfolder,
                           nasSmbRoot, isWarning) {
    const field = frm.fields_dict[fieldname];
    if (!field) return;

    const ev = frappe.utils.escape_html;
    const current = rows.filter(f => f.state !== "Superseded")
        .sort(sortNewestFirst);
    const history = rows.filter(f => f.state === "Superseded")
        .sort(sortNewestFirst);

    const openBtn = openFolderButtonHtml(jobFolder, subfolder, nasSmbRoot);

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
  </div>`;

    if (isWarning && rows.length) {
        html += `<div style="font-size:12px; color:#b91c1c; margin-bottom:6px;">
          These rows do not belong to any known NAS folder. Check them before
          assuming anything about where the file is.
        </div>`;
    }

    html += tableHtml(current);

    if (history.length) {
        html += `
  <details style="margin-top:6px;">
    <summary style="cursor:pointer; font-size:12px; color:#6b7280;">
      Show history (${history.length}) — replaced by a later upload, old bytes not kept
    </summary>
    <div style="margin-top:6px;">${tableHtml(history)}</div>
  </details>`;
    }

    html += `</div>`;

    const $wrapper = field.$wrapper;
    $wrapper.html(html);
    $wrapper.off("click.gravureOpen").on("click.gravureOpen", ".gravure-open-folder", function () {
        const uri = $(this).data("uri");
        if (uri) window.location.href = uri;
    });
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

function tableHtml(list) {
    const ev = frappe.utils.escape_html;
    if (!list.length) {
        return `<div class="text-muted" style="font-size:12px; padding:4px 0;">No files.</div>`;
    }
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
