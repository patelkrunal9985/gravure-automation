/*
 * Dumps the AE CFS configuration tree (script assistants, and anything else
 * asked for) so the Forge station can find the script runner it has to use.
 *
 * Build:
 *   java -jar <classes>\ecj\ecj.jar -1.8 -cp "<classes>\bgclient.jar;<classes>\bgtypes.jar" -d build ForgeCfsTool.java
 * Run:
 *   java -cp "build;<classes>\*" ForgeCfsTool <host> /Resources/ScriptAssistants/
 */

import com.barco.bg.core.server.bgtypes.BG_TTree;
import com.barco.bg.core.server.configserver.CFS_TProxy;

public class ForgeCfsTool {

    private static void dump(BG_TTree tree, String path, int depth) {
        if (tree == null) {
            System.out.println(path + " : <null>");
            return;
        }
        if (depth > 4) {
            return;
        }
        String[] children = tree.GetChildrenList();
        if (children == null || children.length == 0) {
            Object data = tree.GetData();
            System.out.println(path + " = " + (data == null ? "<no data>" : data.toString()));
            return;
        }
        for (String child : children) {
            BG_TTree sub = tree.GetChild(child);
            Object data = sub == null ? null : sub.GetData();
            System.out.println(path + "/" + child + (data == null ? "" : " = " + data.toString()));
            if (sub != null) {
                dump(sub, path + "/" + child, depth + 1);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        String host = args.length > 0 ? args[0] : "localhost";
        String path = args.length > 1 ? args[1] : "/Resources/ScriptAssistants/";

        CFS_TProxy proxy = new CFS_TProxy(host);
        BG_TTree tree = (BG_TTree) proxy.Get(path);
        System.out.println("=== CFS " + path + " ===");
        dump(tree, path, 0);
    }
}
