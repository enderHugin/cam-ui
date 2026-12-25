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
    volatile boolean afondo;     // mirando uno a uno los aparatos de la red (refrescar)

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

    /** El de esa id. (Dos PC con la carpeta de cam-ui copiada de uno a otro tienen la misma: por el nombre.) */
    private Red.Pc de(Red.Pc n) {
        for (Red.Pc p : todos) if (p.id.equals(n.id) && p.nombre.equals(n.nombre) && (!n.id.isEmpty() || p.host.equals(n.host))) return p;
        Red.Pc p = n.id.isEmpty() ? null : de(n.id);
        return p != null && !encendido(p) ? p : null; // (el mismo, con el nombre cambiado)
    }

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
        Red.Pc p = de(n);
        if (p == null) todos.add(p = n);
        else { p.nombre = n.nombre; p.host = n.host; p.puerto = n.puerto; p.ca = n.ca; p.clave = n.clave; p.pack = n.pack; p.app = n.app; p.ver = n.ver; }
        p.visto = ahora();
        guardar();
    }

    /** (del todo, o solo el permiso, si es el PC quien ya no se acuerda) */
    synchronized void olvidar(Red.Pc p) {
        if (!todos.contains(p)) return;
        p.clave = p.ca = "";
        if (!encendido(p)) todos.remove(p);
        guardar();
    }

    private synchronized void oido(Red.Pc n) {
        Red.Pc p = de(n);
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

    /** «Refrescar»: además de preguntar a todos a la vez, uno a uno: hay routers que no dejan pasar lo que va
     *  para todos, y los cam-ui de antes del pack 76 no contestan (pero están, y hay que decirlo). */
    void refrescar() {
        if (afondo) return;
        afondo = true;
        buscar(true);
        new Thread(() -> {
            try {
                java.util.concurrent.ExecutorService e = java.util.concurrent.Executors.newFixedThreadPool(32);
                // primero, donde es más probable y con calma; luego los demás, que son muchos a la vez
                LinkedHashSet<String> l = sitios(), otros = Red.vecinos();
                otros.removeAll(l);
                ArrayList<java.util.concurrent.Future<?>> ya = new ArrayList<>();
                for (final String h : l) ya.add(e.submit(() -> anotar(Red.mirar(h, Red.MOVILES, 4000))));
                for (java.util.concurrent.Future<?> f : ya) f.get(9, java.util.concurrent.TimeUnit.SECONDS);
                for (final String h : otros) e.execute(() -> anotar(Red.mirar(h, Red.MOVILES, 1200)));
                e.shutdown();
                e.awaitTermination(25, java.util.concurrent.TimeUnit.SECONDS);
                e.shutdownNow();
            } catch (Exception x) { Log.i("camui", "refrescar: " + x); }
            afondo = false;
        }, "refrescar").start();
    }

    private void anotar(Red.Pc p) {
        if (p == null) return;
        p.visto = ahora() + (p.id.isEmpty() ? 60000 : 0); // (los antiguos no contestan más: que se queden un rato)
        if (p.id.isEmpty()) p.nombre = "cam-ui en " + p.host;
        p.aMano = true;
        oido(p);
    }

    /** Escrito a mano: un nombre o una IP (con :puerto, si no es el de siempre). ¿Había un cam-ui? Usa la red. */
    boolean aMano(String t) {
        t = t.trim().replaceFirst("^https?://", "").replaceFirst("/.*", "");
        int puerto = Red.MOVILES;
        if (t.matches("[^:]+:\\d{1,5}")) { puerto = Integer.parseInt(t.substring(t.indexOf(':') + 1)); t = t.substring(0, t.indexOf(':')); }
        if (t.isEmpty() || puerto > 65535) return false;
        for (String h : t.contains(".") ? new String[] { t } : new String[] { t, t + ".local", t + ".lan", t + ".home" }) {
            Red.Pc p = Red.mirar(h, puerto, 3000);
            if (p != null) { anotar(p); return true; }
        }
        return false;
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
                        for (final Red.Pc p : ver()) if ((p.conocido() || p.aMano) && !p.id.isEmpty() && ahora() - p.visto > CADA + 1000 && ahora() - desde > 1000) new Thread(() -> llamar(p)).start();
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
        for (Red.Pc p : ver()) if (!p.host.isEmpty()) l.add(p.host);
        try {
            Network n = cm.getActiveNetwork();
            LinkProperties lp = n == null ? null : cm.getLinkProperties(n);
            if (lp != null) for (RouteInfo r : lp.getRoutes()) if (r.isDefaultRoute() && r.getGateway() != null) l.add(r.getGateway().getHostAddress());
        } catch (Exception e) { }
        return l;
    }
}
