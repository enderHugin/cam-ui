// Red.java
package io.github.enderhugin.camui.pantalla;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashSet;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONException;
import org.json.JSONObject;

/** Los cam-ui de la red: encontrarlos, emparejarse y pedirles una conexión. Sin nada de Android (salvo
 *  org.json), para poder probarlo en un PC (tests/ui_app_red.py). */
public final class Red {
    private Red() { }

    /** El puerto UDP por el que se anuncian y se buscan los cam-ui (LAN_PORT en camui.py). */
    public static final int PUERTO = 8557;

    /** El puerto de los móviles en cam-ui, mientras no se cambie en sus Ajustes (PHONECAM_PORT_DEFAULT). */
    public static final int MOVILES = 8555;

    /** Un cam-ui. Lo de arriba se guarda en el móvil; lo de abajo es de ahora mismo. */
    public static final class Pc {
        public String id = "", nombre = "", host = "", ca = "", clave = "";
        public int puerto;
        public int pack, app, ver;      // versión de cam-ui, de la app que ofrece, y puerto de «En la red» (0: apagada)
        public long visto;              // cuándo contestó por última vez (0: aún no)
        public boolean aMano;           // encontrado uno a uno: quizá no conteste a lo que va para todos

        public JSONObject json() throws JSONException {
            return new JSONObject().put("id", id).put("nombre", nombre).put("host", host).put("puerto", puerto)
                .put("ca", ca).put("clave", clave);
        }

        public static Pc de(JSONObject j) {
            Pc p = new Pc();
            p.id = j.optString("id"); p.nombre = j.optString("nombre"); p.host = j.optString("host");
            p.puerto = j.optInt("puerto"); p.ca = j.optString("ca"); p.clave = j.optString("clave");
            return p;
        }

        public boolean conocido() { return !clave.isEmpty() && !ca.isEmpty(); }

        public String base() { return "https://" + host + ":" + puerto; }

        /** Lo que ha contestado ese cam-ui sobre sí mismo. */
        void poner(JSONObject j, long ahora) {
            String n = j.optString("name").replaceAll("[\\x00-\\x1f<>\"]", "");
            if (!n.isEmpty()) nombre = n.length() > 40 ? n.substring(0, 40) : n;
            pack = j.optInt("pack"); app = j.optInt("app"); ver = j.optInt("view");
            visto = ahora;
        }
    }

    /** Pregunta a toda la red quién hay (y a los de «mas», uno a uno: hay redes que no dejan pasar lo que
     *  va para todos). Las respuestas, con oir. */
    public static void preguntar(DatagramSocket s, Collection<String> mas, int puerto) {
        LinkedHashSet<InetAddress> a = new LinkedHashSet<>();
        try {
            s.setBroadcast(true);
            a.add(InetAddress.getByName("255.255.255.255"));
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!n.isUp()) continue;
                for (InterfaceAddress i : n.getInterfaceAddresses()) if (i.getBroadcast() != null) a.add(i.getBroadcast());
            }
        } catch (Exception e) { }
        for (String m : mas) try { InetAddress i = InetAddress.getByName(m); if (Confianza.local(i)) a.add(i); } catch (Exception e) { }
        byte[] d;
        try { d = "{\"camui\":1,\"id\":\"app\",\"q\":2}".getBytes("UTF-8"); } catch (Exception e) { return; }
        for (InetAddress i : a) try { s.send(new DatagramPacket(d, d.length, i, puerto)); } catch (Exception e) { }
    }

    /** Una respuesta a preguntar, o null si no es de un cam-ui. */
    public static Pc oir(DatagramPacket d, long ahora) {
        try {
            JSONObject j = new JSONObject(new String(d.getData(), d.getOffset(), d.getLength(), "UTF-8"));
            Pc p = new Pc();
            p.id = j.optString("id"); p.puerto = j.optInt("cam"); p.host = d.getAddress().getHostAddress();
            if (j.optInt("camui") != 1 || !p.id.matches("[0-9a-f]{32}") || p.puerto <= 0 || p.puerto > 65535) return null;
            p.poner(j, ahora);
            return p;
        } catch (Exception e) { return null; }
    }

    /** Una petición a ese cam-ui. cuerpo null: GET. visto: ver Confianza. Por wifi, una conexión puede
     *  perderse sin más (el móvil acaba de despertar la radio): se intenta tres veces. */
    static JSONObject pedir(String base, String ruta, JSONObject cuerpo, int ms, String huella, String ca, X509Certificate[] visto)
            throws Exception {
        for (int k = 1; ; k++) {
            try { return pedir1(base, ruta, cuerpo, ms, huella, ca, visto); }
            catch (SocketTimeoutException | SocketException e) { if (k == 3) throw e; Thread.sleep(300); }
        }
    }

    private static JSONObject pedir1(String base, String ruta, JSONObject cuerpo, int ms, String huella, String ca, X509Certificate[] visto)
            throws Exception {
        URL u = new URL(base + ruta);
        if (!Confianza.local(InetAddress.getByName(u.getHost()))) throw new IOException("no es de la red local");
        HttpsURLConnection h = (HttpsURLConnection) u.openConnection();
        h.setSSLSocketFactory(Confianza.fabrica(huella, ca, visto));
        h.setHostnameVerifier(Confianza.NOMBRE);
        h.setInstanceFollowRedirects(false);
        h.setUseCaches(false);
        h.setConnectTimeout(ms);
        h.setReadTimeout(ms);
        try {
            if (cuerpo != null) {
                byte[] d = cuerpo.toString().getBytes("UTF-8");
                h.setRequestMethod("POST");
                h.setDoOutput(true);
                h.setFixedLengthStreamingMode(d.length);
                h.setRequestProperty("Content-Type", "application/json");
                try (OutputStream o = h.getOutputStream()) { o.write(d); }
            }
            if (h.getResponseCode() == 404) throw new Antiguo();
            if (h.getResponseCode() != 200) throw new IOException("cam-ui contesta " + h.getResponseCode());
            ByteArrayOutputStream r = new ByteArrayOutputStream();
            try (InputStream in = h.getInputStream()) {
                byte[] b = new byte[4096];
                for (int n; (n = in.read(b)) >= 0; ) { r.write(b, 0, n); if (r.size() > 65536) throw new IOException("respuesta rara"); }
            }
            return new JSONObject(r.toString("UTF-8"));
        } finally { h.disconnect(); }
    }

    /** ¿Está encendido, y es él? Pone al día lo que se sabe de p. huella: la del enlace, si aún no se
     *  tiene su CA (entonces se queda con ella). */
    public static void saludar(Pc p, String huella, int ms) throws Exception {
        JSONObject j = pedir(p.base(), "/app/hello", null, ms, huella, p.ca, null);
        String ca = j.optString("ca"), id = j.optString("id");
        // el nombre de un cam-ui es la huella de su CA: así nadie puede hacerse pasar por otro
        if (!id.matches("[0-9a-f]{32}") || !Confianza.sha256(Confianza.bytes(ca)).startsWith(id)) throw new IOException("respuesta rara");
        if (!p.id.isEmpty() && !p.id.equals(id)) throw new IOException("es otro cam-ui");
        p.id = id;
        if (huella != null || !p.ca.isEmpty()) p.ca = ca;
        p.poner(j, System.currentTimeMillis());
    }

    /** ¿Hay un cam-ui en esa dirección? null: no. Con id vacía: sí, pero antiguo (antes del pack 76), y con
     *  él la app no se entiende. Sin huella ni CA: solo para enseñarlo (al emparejarse se comprueba). */
    public static Pc mirar(String host, int puerto, int ms) {
        try (java.net.Socket s = new java.net.Socket()) {
            InetAddress a = InetAddress.getByName(host);
            if (!Confianza.local(a)) return null;
            s.connect(new java.net.InetSocketAddress(a, puerto), ms); // (primero, si hay algo: es lo rápido)
            host = a.getHostAddress();
        } catch (Exception e) { return null; }
        Pc p = new Pc();
        p.host = host; p.puerto = puerto;
        try {
            JSONObject j = pedir1(p.base(), "/app/hello", null, 4000, null, null, null);
            p.id = j.optString("id");
            if (j.optInt("camui") != 1 || !p.id.matches("[0-9a-f]{32}")) return null;
            p.poner(j, 0);
            return p;
        } catch (Antiguo e) {
            p.id = "";
            try { return pagina(p.base() + "/add").contains("<title>cam-ui") ? p : null; } catch (Exception x) { return null; }
        } catch (Exception e) { return null; }
    }

    private static final class Antiguo extends IOException { Antiguo() { super("ese cam-ui es antiguo: actualízalo"); } }

    private static String pagina(String u) throws Exception {
        HttpsURLConnection h = (HttpsURLConnection) new URL(u).openConnection();
        h.setSSLSocketFactory(Confianza.fabrica(null, null, null));
        h.setHostnameVerifier(Confianza.NOMBRE);
        h.setConnectTimeout(4000);
        h.setReadTimeout(4000);
        try (InputStream in = h.getInputStream()) {
            byte[] b = new byte[2048];
            int k = 0;
            for (int n; k < b.length && (n = in.read(b, k, b.length - k)) >= 0; ) k += n;
            return new String(b, 0, k, "UTF-8");
        } finally { h.disconnect(); }
    }

    /** Todas las direcciones de las redes de casa en las que está este móvil (como mucho 254 por red). */
    public static LinkedHashSet<String> vecinos() {
        LinkedHashSet<String> l = new LinkedHashSet<>();
        try {
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!n.isUp() || n.isLoopback() || n.isPointToPoint()) continue;
                for (InterfaceAddress i : n.getInterfaceAddresses()) {
                    byte[] a = i.getAddress().getAddress();
                    if (a.length != 4 || !i.getAddress().isSiteLocalAddress()) continue;
                    for (int k = 1; k < 255; k++) if (k != (a[3] & 255)) l.add((a[0] & 255) + "." + (a[1] & 255) + "." + (a[2] & 255) + "." + k);
                }
            }
        } catch (Exception e) { }
        return l;
    }

    /** Pide a un cam-ui ya emparejado una conexión: {"sid", "fp"} para la pantalla, {"path"} para la
     *  página de la cámara. null: ya no se acuerda de este móvil. */
    public static JSONObject conexion(Pc p, String movil, boolean camara) throws Exception { return conexion(p, movil, camara ? "cam" : "screen"); }

    /** para: "screen", "cam", o "sync" (hacer de claqueta: el PC abre «Sincronizar»; {"path", "fp"}). */
    public static JSONObject conexion(Pc p, String movil, String para) throws Exception {
        JSONObject r = pedir(p.base(), "/app/session", new JSONObject().put("key", p.clave).put("label", movil)
            .put("kind", para), "sync".equals(para) ? 10000 : 4000, null, p.ca, null);
        if (r.optBoolean("ok")) return r;
        if ("desconocido".equals(r.optString("error"))) return null;
        throw new IOException(r.optString("error", "cam-ui ha dicho que no"));
    }

    /** Emparejarse: empezar (y enseñar codigo), y luego mirar cada segundo hasta que no sea "espera". */
    public static final class Pareja {
        public final String codigo;
        private final Pc p;
        private final String huella, id;

        public Pareja(Pc p, String movil) throws Exception {
            this.p = p;
            byte[] na = new byte[16];
            new SecureRandom().nextBytes(na);
            String a = Confianza.hex(na);
            X509Certificate[] visto = new X509Certificate[1];
            JSONObject r = pedir(p.base(), "/app/pair", new JSONObject().put("commit", Confianza.sha256(a.getBytes("US-ASCII")))
                .put("label", movil), 4000, null, null, visto);
            if (!r.optBoolean("ok")) throw new IOException("ocupado".equals(r.optString("error"))
                ? "En ese PC ya hay otro móvil pidiendo permiso." : "En ese PC han dicho que no. Espera un poco para volver a pedirlo.");
            huella = Confianza.huella(visto[0]);
            id = r.getString("id");
            if (!pedir(p.base(), "/app/reveal", new JSONObject().put("id", id).put("na", a), 4000, huella, null, null).optBoolean("ok"))
                throw new IOException("No se pudo emparejar.");
            // lo mismo que hace el PC (PhoneCamHub.app_code)
            String h = Confianza.sha256((huella + a + r.getString("nb")).getBytes("US-ASCII"));
            codigo = String.format("%06d", Long.parseLong(h.substring(0, 12), 16) % 1000000);
        }

        /** "espera", "no", "caducado", o "si": entonces p ya tiene su clave y su CA, y hay que guardarlo. */
        public String mirar() throws Exception {
            JSONObject r = pedir(p.base(), "/app/state", new JSONObject().put("id", id), 4000, huella, null, null);
            String e = r.optString("state");
            if ("si".equals(e)) {
                saludar(p, huella, 4000);
                p.clave = r.getString("key");
            }
            return e;
        }
    }
}
