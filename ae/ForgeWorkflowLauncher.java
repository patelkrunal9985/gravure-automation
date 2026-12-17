/*
 * Forge workflow launcher - starts the Forge workflow on a file.
 *
 * The task is created through the task manager of the Automation Engine, the
 * same way the Pilot does it when a file is launched with a workflow. The
 * workflow itself is read from the ticket server, so the workflow that runs
 * is always the one that is stored on the server.
 *
 * The job folder is set explicitly: the Automation Engine creates the script
 * output folder (<job folder>/AEScriptOut/<short id>) as the BGSYSTEM service
 * account, so the job folder has to be a local folder it can write to.
 *
 * Build (the AE install ships the Eclipse compiler, there is no JDK here):
 *
 *   java -jar C:\Esko\bg_prog_fastservercltnt_v222\classes\ecj\ecj.jar ^
 *        -1.8 -cp "<classes>\bgclient.jar;<classes>\bgtypes.jar" ^
 *        -d build ForgeWorkflowLauncher.java
 *
 * Run:
 *
 *   java -cp "build;<classes>\*" ForgeWorkflowLauncher ^
 *        <host> "swft/FORGE Process" <input file> [user] [job folder]
 *
 * Exit codes: 0 the task ended, 1 the task did not end in time, 2 the task
 * could not be started.
 */

import com.barco.bg.core.server.bgtypes.BG_TURL;
import com.barco.bg.core.server.bgtypes.BG_TUserInfo;
import com.barco.bg.core.server.taskmanager.jsrv.TM_TProxy;
import com.barco.bg.core.server.ticket.AT_TProxy;
import com.barco.bg.core.server.ticket.AT_TTicket;

import java.util.Date;
import java.util.Hashtable;
import java.util.Vector;

public class ForgeWorkflowLauncher {

    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            System.out.println("usage: ForgeWorkflowLauncher <host> <ticket path> <input file> [user] [job folder]");
            System.exit(2);
        }

        String host = args[0];
        String ticketPath = args[1];
        String inputFile = args[2];
        String user = args.length > 3 && args[3].length() > 0 ? args[3] : "AE2211";
        String jobFolder = args.length > 4 ? args[4] : "";

        AT_TProxy atProxy = new AT_TProxy(host);
        AT_TTicket ticket = atProxy.Load(ticketPath);
        System.out.println("loaded    : " + ticket.Name());
        System.out.println("task type : " + ticket.TaskName());

        ticket.SetUserName(new BG_TUserInfo(user, "", "", ""));
        ticket.SetCreationTime(new Date());
        ticket.SetPriority(10);
        ticket.SetSourceType("TaskLauncher");

        if (jobFolder.length() > 0) {
            ticket.SetJobFolder(jobFolder);
            System.out.println("job folder: " + jobFolder);
        }

        BG_TURL url;
        if (inputFile.startsWith("file://")) {
            url = new BG_TURL(inputFile);
        }
        else {
            // The native helper that turns a local path into a BG_TURL is not
            // available outside the engine, so the file URL is built here.
            // The path is percent encoded: a name with a space (or any other
            // reserved character) would otherwise break the URL parser.
            String path = inputFile.replace('\\', '/');
            if (path.length() > 1 && path.charAt(1) == ':') {
                path = "/" + path;
            }
            url = new BG_TURL("file://" + encodePath(path));
        }
        System.out.println("input     : " + url);

        Vector<BG_TURL> inputs = new Vector<BG_TURL>();
        inputs.addElement(url);
        ticket.SetInputs(inputs);

        TM_TProxy taskManager = new TM_TProxy(host);
        String taskId = taskManager.CreateTask(ticket);
        System.out.println("task id   : " + taskId);

        // watch the task until it ends
        boolean ended = false;
        for (int i = 0; i < 900; i++) {
            Thread.sleep(2000);
            Hashtable<String, Object> info = taskManager.GetTaskInfo(taskId);
            if (info == null) {
                System.out.println("no task info");
                continue;
            }
            Object endedAt = info.get("Ended");
            Object status = info.get("ExecutionStatus");
            if (i % 5 == 0) {
                System.out.println("  status=" + status + " ended=" + endedAt);
            }
            if (endedAt != null && endedAt.toString().length() > 0) {
                System.out.println("task info : " + info);
                ended = true;
                break;
            }
        }

        if (!ended) {
            System.out.println("the task did not end in time");
            System.exit(1);
        }
    }

    /**
     * Percent encodes a file path for a file:// URL.
     *
     * The letters, digits and the separators are kept, everything else is
     * written as its UTF-8 bytes in %xx form. The drive letter colon is
     * encoded as well, which is the form the engine itself uses.
     */
    private static String encodePath(String path) {
        StringBuilder out = new StringBuilder();
        byte[] bytes = path.getBytes(java.nio.charset.StandardCharsets.UTF_8);
        for (byte raw : bytes) {
            int value = raw & 0xff;
            char c = (char) value;
            boolean plain = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
                    || (c >= '0' && c <= '9')
                    || c == '/' || c == '-' || c == '_' || c == '.' || c == '~';
            if (plain) {
                out.append(c);
            } else {
                out.append('%');
                String hex = Integer.toHexString(value);
                if (hex.length() < 2) {
                    out.append('0');
                }
                out.append(hex);
            }
        }
        return out.toString();
    }
}
