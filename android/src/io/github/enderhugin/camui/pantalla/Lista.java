// Lista.java
package io.github.enderhugin.camui.pantalla;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.RouteInfo;
import android.os.SystemClock;
import android.util.Log;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.SocketTimeoutException;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import org.json.JSONArray;

/** Los cam-ui que este móvil conoce (guardados para siempre, hasta «Olvidar») y los que se ven ahora en la
 *  red. Busca mientras la app está a la vista. */
final class Lista {
    static final long CADA = 3000, VIVO = 9000;

    private final SharedPreferences pr;
    private final ConnectivityManager cm;
    private final ArrayList<Red.Pc> todos = new ArrayList<>(); // protegida por «this»
    private volatile Thread hilo;
    private volatile long desde; // desde cuándo se busca

    Lista(Context c) {
        pr = c.getSharedPreferences("pcs", Context.MODE_PRIVATE);
        cm = (ConnectivityManager) c.getSystemService(Context.CONNECTIVITY_SERVICE);
        try {
            JSONArray a = new JSONArray(pr.getString("lista", "[]"));
            for (int i = 0; i < a.length(); i++) {
                Red.Pc p = Red.Pc.de(a.getJSONObject(i));
                if (p.conocido()) todos.add(p);
            }
        } catch (Exception e) { Log.w("camui", "lista guardada", e); }
    }

    synchronized List<Red.Pc> ver() { return new ArrayList<>(todos); }

    synchronized Red.Pc de(String id) { for (Red.Pc p : todos) if (p.id.equals(id)) return p; return null; }

    boolean encendido(Red.Pc p) { return p.visto > 0 && ahora() - p.visto < VIVO; }

    /** Aún no ha dado tiempo a que conteste. */
    boolean buscando() { return ahora() - desde < 5000; }

    static long ahora() { return SystemClock.elapsedRealtime(); }

    private void guardar() {
        JSONArray a = new JSONArray();
        try { for (Red.Pc p : todos) if (p.conocido()) a.put(p.json()); } catch (Exception e) { return; }
        pr.edit().putString("lista", a.toString()).apply();
    }

    /** Este móvil ya tiene permiso en ese cam-ui: no se vuelve a preguntar. */
    synchronized void recordar(Red.Pc n) {
        Red.Pc p = de(n.id);
        if (p == null) todos.add(p = n);
        else { p.nombre = n.nombre; p.host = n.host; p.puerto = n.puerto; p.ca = n.ca; p.clave = n.clave; p.pack = n.pack; p.app = n.app; p.ver = n.ver; }
        p.visto = ahora();
        guardar();
    }

    /** (del todo, o solo el permiso, si es el PC quien ya no se acuerda) */
    synchronized void olvidar(String id) {
        Red.Pc p = de(id);
        if (p == null) return;
        p.clave = p.ca = "";
        if (!encendido(p)) todos.remove(p);
        guardar();
    }

    private synchronized void oido(Red.Pc n) {
        Red.Pc p = de(n.id);
        if (p == null) { todos.add(n); return; }
        // un PC con cable y wifi contesta desde los dos sitios: nos quedamos con uno mientras valga
        boolean mover = !p.host.equals(n.host) || p.puerto != n.puerto;
        if (mover && encendido(p) && p.puerto == n.puerto) return;
        p.nombre = n.nombre; p.pack = n.pack; p.app = n.app; p.ver = n.ver; p.visto = n.visto;
        if (mover) { p.host = n.host; p.puerto = n.puerto; guardar(); } // (su IP ha cambiado)
    }

    private synchronized void limpiar() {
        for (int i = todos.size() - 1; i >= 0; i--) if (!todos.get(i).conocido() && !encendido(todos.get(i))) todos.remove(i);
    }

    void buscar(boolean si) {
        Thread t = hilo;
        hilo = null;
        if (t != null) t.interrupt();
        if (!si) return;
        desde = ahora();
        hilo = new Thread(this::bucle, "buscar");
        hilo.start();
    }

    private void bucle() {
        final Thread yo = Thread.currentThread();
        while (hilo == yo) {
            try (DatagramSocket s = new DatagramSocket()) {
                s.setSoTimeout(300);
                long otra = 0;
                while (hilo == yo) {
                    if (ahora() >= otra) {
                        otra = ahora() + CADA;
                        limpiar();
                        Red.preguntar(s, sitios(), Red.PUERTO);
                        // a los conocidos que no han contestado así, se les llama a su puerta
                        for (final Red.Pc p : ver()) if (p.conocido() && ahora() - p.visto > CADA + 1000 && ahora() - desde > 1000) new Thread(() -> llamar(p)).start();
                    }
                    DatagramPacket d = new DatagramPacket(new byte[2048], 2048);
                    try { s.receive(d); } catch (SocketTimeoutException e) { continue; }
                    Red.Pc n = Red.oir(d, ahora());
                    if (n != null) oido(n);
                }
            } catch (Exception e) {
                Log.i("camui", "buscar: " + e);
                try { Thread.sleep(1000); } catch (InterruptedException x) { }
            }
        }
    }

    private void llamar(Red.Pc p) {
        Red.Pc q = new Red.Pc();
        q.id = p.id; q.host = p.host; q.puerto = p.puerto; q.ca = p.ca;
        try {
            Red.saludar(q, null, 2000);
            synchronized (this) {
                if (!p.host.equals(q.host) || p.puerto != q.puerto) return;
                p.nombre = q.nombre; p.pack = q.pack; p.app = q.app; p.ver = q.ver; p.visto = ahora();
            }
        } catch (Exception e) { }
    }

    /** Dónde más preguntar: donde estaban la última vez, y el router (que es el PC, si la wifi la da él). */
    private LinkedHashSet<String> sitios() {
        LinkedHashSet<String> l = new LinkedHashSet<>();
        for (Red.Pc p : ver()) l.add(p.host);
        try {
            Network n = cm.getActiveNetwork();
            LinkProperties lp = n == null ? null : cm.getLinkProperties(n);
            if (lp != null) for (RouteInfo r : lp.getRoutes()) if (r.isDefaultRoute() && r.getGateway() != null) l.add(r.getGateway().getHostAddress());
        } catch (Exception e) { }
        return l;
    }
}
