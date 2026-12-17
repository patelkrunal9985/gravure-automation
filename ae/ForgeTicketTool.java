/*
 * Forge ticket tool — creates and checks the Forge workflow on the
 * Automation Engine ticket server through its own client API.
 *
 * It uses the AE client library that is already installed on this box
 * (bgclient.jar / bgtypes.jar). The ticket server is addressed through the
 * normal BG service directory, exactly like the AE Pilot does it, so the
 * server performs its normal "Save" handling: it writes the ticket file,
 * updates tickets.idx and publishes the change.
 *
 * Build (no JDK on this box, the AE install ships the Eclipse compiler):
 *
 *   java -jar C:\Esko\bg_prog_fastservercltnt_v222\classes\ecj\ecj.jar ^
 *        -1.8 -cp "<classes>\bgclient.jar;<classes>\bgtypes.jar" ^
 *        -d build ForgeTicketTool.java
 *
 * Run:
 *
 *   java -cp "build;<classes>\*" ForgeTicketTool <host> list
 *   java -cp "build;<classes>\*" ForgeTicketTool <host> load  <ticket path>
 *   java -cp "build;<classes>\*" ForgeTicketTool <host> save  <file> <ticket path>
 *   java -cp "build;<classes>\*" ForgeTicketTool <host> delete <ticket path>
 */

import com.barco.bg.core.server.bgtypes.BG_TInputStream;
import com.barco.bg.core.server.bgtypes.BG_TList;
import com.barco.bg.core.server.ticket.AT_TProxy;
import com.barco.bg.core.server.ticket.AT_TTicket;

import java.io.ByteArrayInputStream;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Enumeration;

public class ForgeTicketTool {

    private static void usage() {
        System.out.println("usage: ForgeTicketTool <host> list|load|save|delete [args]");
        System.out.println("  list                         every workflow ticket name");
        System.out.println("  load  <ticket path>          read a ticket from the server");
        System.out.println("  save  <file> <ticket path>   save a ticket file to the server");
        System.out.println("  delete <ticket path>         remove a ticket from the server");
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            usage();
            System.exit(2);
        }

        String host = args[0];
        String mode = args[1];

        AT_TProxy proxy = new AT_TProxy(host);
        System.out.println("connected to " + host);

        if ("list".equals(mode)) {
            BG_TList<?> list = proxy.TicketsAt("swft");
            Enumeration<?> items = list.elements();
            while (items.hasMoreElements()) {
                Object item = items.nextElement();
                System.out.println("  " + item);
            }
        }
        else if ("load".equals(mode)) {
            AT_TTicket ticket = proxy.Load(args[2]);
            System.out.println("loaded  " + args[2] + "  name=" + ticket.Name());
        }
        else if ("save".equals(mode)) {
            byte[] data = Files.readAllBytes(Paths.get(args[2]));
            BG_TInputStream stream = new BG_TInputStream(new ByteArrayInputStream(data));
            AT_TTicket ticket = (AT_TTicket) stream.ReadObject();
            System.out.println("ticket in file : " + ticket.Name());
            System.out.println("saving as      : " + args[3]);
            proxy.Save(args[3], ticket);
            System.out.println("saved");
        }
        else if ("delete".equals(mode)) {
            proxy.Delete(args[2]);
            System.out.println("deleted " + args[2]);
        }
        else {
            usage();
            System.exit(2);
        }
    }
}
