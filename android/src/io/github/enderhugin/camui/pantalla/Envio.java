// Envio.java
package io.github.enderhugin.camui.pantalla;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.Socket;
import java.net.URL;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** Manda fotogramas y sonido a cam-ui, igual que la página del móvil (/cam/ingest y /cam/audio). Sin nada
 *  de Android, para poder probarlo en un PC (tests/unit_android_envio.py).
 *  El certificado de cam-ui es suyo propio: en vez de fiarse de cualquiera, solo vale el que tenga la
 *  huella que venía en el enlace. Y solo a equipos de la red local. */
public final class Envio {
    // lo que identifica a cam-ui es la huella, no el nombre. Tiene que ser SIEMPRE el mismo objeto: Android
    // solo reutiliza la conexión si lo es; con uno nuevo por envío (como en la 1.0), cada imagen abría una
    // conexión segura nueva, y por wifi quedaban muy pocos fotogramas por segundo
    private static final HostnameVerifier NOMBRE = new HostnameVerifier() {
        public boolean verify(String x, SSLSession y) { return true; }
    };

    private final String base, sid;
    private final SSLSocketFactory ssl;

    public Envio(String base, String sid, final String huella) throws Exception {
        URL u = new URL(base);
        if (!"https".equals(u.getProtocol()) || !sid.matches("[A-Za-z0-9_-]{4,64}") || !huella.matches("[0-9a-f]{64}"))
            throw new IOException("Enlace no válido");
        this.base = "https://" + u.getAuthority();
        this.sid = sid;
        SSLContext c = SSLContext.getInstance("TLS");
        c.init(null, new TrustManager[] { new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] x, String a) throws CertificateException { throw new CertificateException(); }
            public void checkServerTrusted(X509Certificate[] x, String a) throws CertificateException {
                try {
                    StringBuilder h = new StringBuilder();
                    for (byte b : MessageDigest.getInstance("SHA-256").digest(x[0].getEncoded())) h.append(String.format("%02x", b & 255));
                    if (h.toString().equals(huella)) return;
                } catch (Exception e) { throw new CertificateException(e); }
                throw new CertificateException("no es el cam-ui del enlace");
            }
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        } }, new SecureRandom());
        ssl = new SinEsperas(c.getSocketFactory());
    }

    /** Conexiones que mandan cada trozo en cuanto lo tienen (si no, el final de cada imagen puede esperar). */
    private static final class SinEsperas extends SSLSocketFactory {
        private final SSLSocketFactory f;
        SinEsperas(SSLSocketFactory f) { this.f = f; }
        private static Socket ya(Socket s) throws IOException { s.setTcpNoDelay(true); return s; }
        public String[] getDefaultCipherSuites() { return f.getDefaultCipherSuites(); }
        public String[] getSupportedCipherSuites() { return f.getSupportedCipherSuites(); }
        public Socket createSocket() throws IOException { return ya(f.createSocket()); }
        public Socket createSocket(Socket s, String h, int p, boolean c) throws IOException { ya(s); return f.createSocket(s, h, p, c); }
        public Socket createSocket(String h, int p) throws IOException { return ya(f.createSocket(h, p)); }
        public Socket createSocket(String h, int p, InetAddress l, int q) throws IOException { return ya(f.createSocket(h, p, l, q)); }
        public Socket createSocket(InetAddress h, int p) throws IOException { return ya(f.createSocket(h, p)); }
        public Socket createSocket(InetAddress h, int p, InetAddress l, int q) throws IOException { return ya(f.createSocket(h, p, l, q)); }
    }

    /** true si ese equipo es de la red local (o de una VPN personal tipo Tailscale). Usa la red. */
    public boolean esLocal() throws IOException {
        InetAddress a = InetAddress.getByName(new URL(base).getHost());
        byte[] b = a.getAddress();
        return a.isSiteLocalAddress() || a.isLinkLocalAddress() || a.isLoopbackAddress()
            || (b.length == 16 && (b[0] & 0xfe) == 0xfc) || (b.length == 4 && (b[0] & 255) == 100 && (b[1] & 0xc0) == 64);
    }

    /** Código HTTP (200: bien; 404: cam-ui ya no conoce esta conexión). */
    public int fotograma(byte[] jpg, long seq, String stats) throws IOException {
        return post("/cam/ingest/", jpg, jpg.length, "X-Camui-Seq", Long.toString(seq), "X-Camui-Stats", stats);
    }

    /** PCM de 16 bits, mono. primera: número de su primera muestra desde que empezó el sonido. */
    public int sonido(byte[] pcm, int hz, long primera) throws IOException {
        return post("/cam/audio/", pcm, pcm.length, "X-Camui-Rate", Integer.toString(hz), "X-Camui-AFrame", Long.toString(primera));
    }

    private int post(String ruta, byte[] d, int n, String... cab) throws IOException {
        HttpsURLConnection h = (HttpsURLConnection) new URL(base + ruta + sid).openConnection();
        h.setSSLSocketFactory(ssl);
        h.setHostnameVerifier(NOMBRE);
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
