// Claqueta.java
package io.github.enderhugin.camui.pantalla;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.media.AudioManager;
import android.net.http.SslCertificate;
import android.net.http.SslError;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

/** «Sincronizar» dentro de la app: la página de la claqueta de cam-ui (la misma que abre el QR), a pantalla
 *  completa, con el brillo al máximo, sin apagarse y con el volumen alto. Al salir, todo como estaba. Solo se
 *  fía de ese cam-ui (la huella de su certificado llega por la conexión ya comprobada: Red.conexion). */
public class Claqueta extends Activity {
    private WebView w;
    private int volumen = -1;

    @SuppressLint("SetJavaScriptEnabled")
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        final String u = getIntent().getStringExtra("u"), fp = getIntent().getStringExtra("fp");
        if (u == null || fp == null) { finish(); return; }
        final String base = u.substring(0, u.indexOf('/', 8) + 1);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        WindowManager.LayoutParams l = getWindow().getAttributes();
        l.screenBrightness = 1f;
        getWindow().setAttributes(l);
        try {
            w = new WebView(this);
        } catch (Exception e) { // (un Android sin el componente que enseña páginas)
            Log.w("camui", "claqueta", e);
            Toast.makeText(this, "Este Android no puede enseñarla aquí: abre el código de la ventana del PC.", Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        w.setBackgroundColor(Color.BLACK);
        WebSettings s = w.getSettings();
        s.setJavaScriptEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        w.setWebViewClient(new WebViewClient() {
            @Override public void onReceivedSslError(WebView v, SslErrorHandler h, SslError e) {
                boolean es = false;
                try {
                    byte[] c = SslCertificate.saveState(e.getCertificate()).getByteArray("x509-certificate");
                    es = c != null && e.getUrl().startsWith(base) && fp.equals(Confianza.sha256(c));
                } catch (Exception x) { Log.w("camui", "certificado", x); }
                if (es) h.proceed(); else h.cancel();
            }
            @SuppressWarnings("deprecation")
            @Override public boolean shouldOverrideUrlLoading(WebView v, String d) {
                if ("camui-app:volver".equals(d)) finish();
                return !d.startsWith(base);
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (!r.isForMainFrame()) return;
                Toast.makeText(Claqueta.this, "Ese cam-ui no contesta ahora mismo. Prueba otra vez.", Toast.LENGTH_LONG).show();
                finish();
            }
        });
        setContentView(w);
        w.loadUrl(u);
    }

    @SuppressWarnings("deprecation")
    @Override public void onWindowFocusChanged(boolean si) {
        super.onWindowFocusChanged(si);
        if (si) getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
    }

    /** Los pitidos se tienen que oír en el micrófono del PC: tres cuartos del volumen, como poco. */
    private void alto(boolean si) {
        try {
            AudioManager a = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
            int m = a.getStreamMaxVolume(AudioManager.STREAM_MUSIC), ahora = a.getStreamVolume(AudioManager.STREAM_MUSIC);
            if (si && ahora < m * 3 / 4) { volumen = ahora; a.setStreamVolume(AudioManager.STREAM_MUSIC, m * 3 / 4, 0); }
            else if (!si && volumen >= 0) { if (ahora == m * 3 / 4) a.setStreamVolume(AudioManager.STREAM_MUSIC, volumen, 0); volumen = -1; }
        } catch (Exception e) { Log.i("camui", "volumen: " + e); } // (en «No molestar» puede no dejar)
    }

    @Override protected void onStart() { super.onStart(); alto(true); }
    @Override protected void onStop() { alto(false); super.onStop(); }
    @Override protected void onDestroy() { if (w != null) { w.destroy(); w = null; } super.onDestroy(); }
}
