/**
 * Gravure Job — Auto-refresh integrated into form actions
 *
 * Adds refresh controls to the form's button area using frm.add_custom_button
 */

frappe.ui.form.on("Gravure Job", {
    refresh(frm) {
        if (frm.is_new()) return;
        
        addAutoRefreshButtons(frm);
        startAutoRefresh(frm);
    },
    
    onload(frm) {
        if (frm.is_new()) return;
        frm.__gravure_last_state = {
            workflow_state: frm.doc.workflow_state,
            files_hash: hashFiles(frm.doc.files || [])
        };
    }
});

function addAutoRefreshButtons(frm) {
    // Add custom buttons to the form's action area
    frm.add_custom_button("⟳ Auto-refresh: ON", function() {
        window.gravureAutoRefreshPaused = !window.gravureAutoRefreshPaused;
        // Can't easily update label without DOM access, but toggle works
    }, "Auto Refresh");
    
    frm.add_custom_button("⟳ Refresh Now", function() {
        // Ask the worker to re-scan the NAS (read-only) for files dropped in
        // by hand, then reload once the request is stored. The worker clears
        // scan_requested after it has written any new Manual rows.
        const done = function () { frm.reload_doc(); };
        frappe.call({
            method: "frappe.client.set_value",
            args: {
                doctype: "Gravure Job",
                name: frm.doc.name,
                fieldname: { scan_requested: 1 }
            },
            callback: done,
            error: done
        });
    }, "Auto Refresh");
}

function startAutoRefresh(frm) {
    if (window.gravureAutoRefreshTimer) {
        clearInterval(window.gravureAutoRefreshTimer);
    }
    
    window.gravureAutoRefreshTimer = setInterval(async function() {
        if (window.gravureAutoRefreshPaused) return;
        if (frm.is_new()) return;
        
        try {
            const response = await frappe.call({
                method: "frappe.client.get",
                args: { doctype: "Gravure Job", name: frm.doc.name },
                freeze: false
            });
            
            if (!response.message) return;
            
            const serverDoc = response.message;
            const localDoc = frm.doc;
            
            // Check workflow_state
            if (serverDoc.workflow_state !== localDoc.workflow_state) {
                console.log("[Gravure] Workflow state changed:", localDoc.workflow_state, "->", serverDoc.workflow_state);
                frm.reload_doc();
                return;
            }
            
            // Check files
            const serverFilesHash = hashFiles(serverDoc.files || []);
            const localFilesHash = hashFiles(localDoc.files || []);
            
            if (serverFilesHash !== localFilesHash) {
                console.log("[Gravure] Files changed, reloading...");
                frm.reload_doc();
                return;
            }
            
        } catch (err) {
            console.warn("[Gravure] Auto-refresh check failed:", err);
        }
    }, 10000); // 10 seconds
}

function hashFiles(files) {
    if (!files || !files.length) return "empty";
    return files.map(f => `${f.filename}|${f.state}|${f.full_path || ""}|${f.sha256 || ""}`).join(";");
}
