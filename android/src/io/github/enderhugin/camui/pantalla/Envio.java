// Envio.java
package io.github.enderhugin.camui.pantalla;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSocketFactory;

/** Manda fotogramas y sonido a cam-ui, igual que la página del móvil (/cam/ingest y /cam/audio). Sin nada
 *  de Android, para poder probarlo en un PC (tests/ui_phone_screen.py). Solo al cam-ui del enlace (ver
 *  Confianza), y solo a equipos de la red local. */
public final class Envio {
    private final String base, sid;
    private final SSLSocketFactory ssl;

    public Envio(String base, String sid, String huella) throws Exception { this(base, sid, huella, null); }

    public Envio(String base, String sid, String huella, String ca) throws Exception {
        URL u = new URL(base);
        if (!"https".equals(u.getProtocol()) || !sid.matches("[A-Za-z0-9_-]{4,64}") || !huella.matches("[0-9a-f]{64}"))
            throw new IOException("Enlace no válido");
        this.base = "https://" + u.getAuthority();
        this.sid = sid;
        ssl = Confianza.fabrica(huella, ca, null);
    }

    /** true si ese equipo es de la red local (o de una VPN personal tipo Tailscale). Usa la red. */
    public boolean esLocal() throws IOException { return Confianza.local(InetAddress.getByName(new URL(base).getHost())); }

    /** Código HTTP (200: bien; 404: cam-ui ya no conoce esta conexión). */
    public int fotograma(byte[] jpg, long seq, String stats) throws IOException { return fotograma(jpg, seq, stats, 0, 0); }

    /** tomada, ahora: cuándo se tomó la imagen y qué hora es, en ms del reloj de este móvil (el que sea,
     *  mientras sea el mismo): con eso cam-ui sabe lo que tarda en llegar, y las demás cámaras la esperan. */
    public int fotograma(byte[] jpg, long seq, String stats, long tomada, long ahora) throws IOException {
        return tomada <= 0 ? post("/cam/ingest/", jpg, jpg.length, "X-Camui-Seq", Long.toString(seq), "X-Camui-Stats", stats)
            : post("/cam/ingest/", jpg, jpg.length, "X-Camui-Seq", Long.toString(seq), "X-Camui-Stats", stats, "X-Camui-Hora", tomada + " " + ahora);
    }

    /** PCM de 16 bits, mono. primera: número de su primera muestra desde que empezó el sonido. */
    public int sonido(byte[] pcm, int hz, long primera) throws IOException {
        return post("/cam/audio/", pcm, pcm.length, "X-Camui-Rate", Integer.toString(hz), "X-Camui-AFrame", Long.toString(primera));
    }

    private int post(String ruta, byte[] d, int n, String... cab) throws IOException {
        HttpsURLConnection h = (HttpsURLConnection) new URL(base + ruta + sid).openConnection();
        h.setSSLSocketFactory(ssl);
        h.setHostnameVerifier(Confianza.NOMBRE);
        h.setInstanceFollowRedirects(false);
        h.setConnectTimeout(5000);
        h.setReadTimeout(8000);
        h.setRequestMethod("POST");
        h.setDoOutput(true);
        h.setFixedLengthStreamingMode(n);
        h.setRequestProperty("Content-Type", "application/octet-stream");
        h.setRequestProperty("User-Agent", "cam-ui-pantalla (Android)");
        for (int i = 0; i < cab.length; i += 2) h.setRequestProperty(cab[i], cab[i + 1]);
        try (OutputStream o = h.getOutputStream()) { o.write(d, 0, n); }
        int code = h.getResponseCode();
        // hay que leer la respuesta entera para que la conexión se reutilice
        InputStream in = code >= HttpURLConnection.HTTP_BAD_REQUEST ? h.getErrorStream() : h.getInputStream();
        if (in != null) { byte[] b = new byte[512]; while (in.read(b) >= 0) { } in.close(); }
        return code;
    }
}
