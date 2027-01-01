// Confianza.java
package io.github.enderhugin.camui.pantalla;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.Socket;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** De qué cam-ui se fía la app. El certificado de cada cam-ui es suyo propio: vale el que tenga la huella
 *  que venía en el enlace, o el que esté firmado por la CA que ese cam-ui dio al emparejarse. (El
 *  certificado cambia cuando cambia la IP del PC; la CA, nunca.) */
final class Confianza {
    private Confianza() { }

    // lo que identifica a cam-ui es la huella o la CA, no el nombre. Tiene que ser SIEMPRE el mismo objeto:
    // Android solo reutiliza la conexión si lo es; con uno nuevo por envío (como en la 1.0), cada imagen abría
    // una conexión segura nueva, y por wifi quedaban muy pocos fotogramas por segundo
    static final HostnameVerifier NOMBRE = new HostnameVerifier() {
        // (de quién es lo ha mirado ya «fabrica»; aquí, que el certificado sea el de un cam-ui)
        public boolean verify(String x, SSLSession y) {
            try { return ((X509Certificate) y.getPeerCertificates()[0]).getSubjectX500Principal().getName().contains("cam-ui"); }
            catch (Exception e) { return false; }
        }
    };

    /** huella: sha256 del certificado, o null. ca: la CA (DER, en hexadecimal), o null. Sin ninguna de las
     *  dos vale cualquiera, y solo para emparejarse: el código que sale en los dos lados dice si es él.
     *  visto: si no es null, ahí queda el certificado que ha enseñado. */
    static SSLSocketFactory fabrica(final String huella, String ca, final X509Certificate[] visto) throws Exception {
        final X509Certificate firma = ca == null || ca.isEmpty() ? null
            : (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(new ByteArrayInputStream(bytes(ca)));
        SSLContext c = SSLContext.getInstance("TLS");
        c.init(null, new TrustManager[] { new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] x, String a) throws CertificateException { throw new CertificateException(); }
            public void checkServerTrusted(X509Certificate[] x, String a) throws CertificateException {
                if (visto != null) visto[0] = x[0];
                if (huella == null && firma == null) return;
                try { if (huella != null && huella(x[0]).equals(huella)) return; } catch (Exception e) { throw new CertificateException(e); }
                // (sin mirar fechas: hay móviles con el reloj mal, y la firma ya dice quién es)
                try { if (firma != null) { x[0].verify(firma.getPublicKey()); return; } } catch (Exception e) { }
                throw new CertificateException("no es ese cam-ui");
            }
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        } }, new SecureRandom());
        return new SinEsperas(c.getSocketFactory());
    }

    static String huella(X509Certificate c) throws Exception { return sha256(c.getEncoded()); }

    static String sha256(byte[] b) throws Exception { return hex(MessageDigest.getInstance("SHA-256").digest(b)); }

    static String hex(byte[] d) {
        StringBuilder h = new StringBuilder();
        for (byte b : d) h.append(Character.forDigit((b >> 4) & 15, 16)).append(Character.forDigit(b & 15, 16));
        return h.toString();
    }

    static byte[] bytes(String h) throws IOException {
        if (h.length() % 2 != 0 || !h.matches("[0-9a-f]*")) throw new IOException("no es hexadecimal");
        byte[] b = new byte[h.length() / 2];
        for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(h.substring(2 * i, 2 * i + 2), 16);
        return b;
    }

    /** ¿Es un equipo de la red local (o de una VPN personal tipo Tailscale)? */
    static boolean local(InetAddress a) {
        byte[] b = a.getAddress();
        return a.isSiteLocalAddress() || a.isLinkLocalAddress() || a.isLoopbackAddress()
            || (b.length == 16 && (b[0] & 0xfe) == 0xfc) || (b.length == 4 && (b[0] & 255) == 100 && (b[1] & 0xc0) == 64);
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
}
