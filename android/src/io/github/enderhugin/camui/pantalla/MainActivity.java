// MainActivity.java
package io.github.enderhugin.camui.pantalla;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.view.Gravity;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.ArrayList;

/** Se abre desde la página del móvil de cam-ui con camui://pantalla?b=...&s=...&f=...&n=...&q=... */
public class MainActivity extends Activity {
    private static final int PERMISOS = 1, PANTALLA = 2;
    private static Uri enlace;
    private TextView texto;
    private Button boton;
    private final Handler h = new Handler();

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setGravity(Gravity.CENTER);
        int p = (int) (24 * getResources().getDisplayMetrics().density);
        l.setPadding(p, p, p, p);
        texto = new TextView(this);
        texto.setTextSize(18);
        texto.setGravity(Gravity.CENTER);
        boton = new Button(this);
        l.addView(texto);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        lp.topMargin = p;
        l.addView(boton, lp);
        final SharedPreferences pr = getSharedPreferences("ajustes", MODE_PRIVATE);
        PantallaService.girar = pr.getBoolean("girar", true);
        CheckBox g = new CheckBox(this);
        g.setText("Girar la imagen según cómo sujetes el móvil, aunque la app que enseñas no gire (videollamadas)");
        g.setChecked(PantallaService.girar);
        g.setOnCheckedChangeListener((v, si) -> { PantallaService.girar = si; pr.edit().putBoolean("girar", si).apply(); });
        LinearLayout.LayoutParams lg = new LinearLayout.LayoutParams(-2, -2);
        lg.topMargin = p;
        l.addView(g, lg);
        setContentView(l);
        boton.setOnClickListener(v -> {
            if (PantallaService.activo) startService(new Intent(this, PantallaService.class).setAction("parar"));
            else empezar();
        });
        if (b == null) abrir(getIntent());
    }

    @Override protected void onNewIntent(Intent i) { super.onNewIntent(i); abrir(i); }

    private void abrir(Intent i) {
        Uri u = i == null ? null : i.getData();
        // (si se reabre desde «recientes», Android repite el enlace de la otra vez: no se empieza solo)
        if (u == null || (i.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return;
        enlace = u;
        PantallaService.aviso = "";
        empezar();
    }

    private void empezar() {
        if (enlace == null) return;
        ArrayList<String> faltan = new ArrayList<>();
        if (Build.VERSION.SDK_INT >= 29) falta(faltan, Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33) falta(faltan, Manifest.permission.POST_NOTIFICATIONS);
        if (faltan.isEmpty()) pedirPantalla();
        else requestPermissions(faltan.toArray(new String[0]), PERMISOS);
    }

    private void falta(ArrayList<String> l, String p) {
        if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) l.add(p);
    }

    // sin esos permisos también vale: solo se pierde el sonido, o el aviso
    @Override public void onRequestPermissionsResult(int r, String[] p, int[] g) { if (r == PERMISOS) pedirPantalla(); }

    private void pedirPantalla() {
        MediaProjectionManager m = (MediaProjectionManager) getSystemService(Context.MEDIA_PROJECTION_SERVICE);
        // Android 14 o más nuevo propondría compartir una sola app: aquí, la pantalla entera
        startActivityForResult(Build.VERSION.SDK_INT >= 34
            ? m.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
            : m.createScreenCaptureIntent(), PANTALLA);
    }

    @Override protected void onActivityResult(int r, int res, Intent d) {
        if (r != PANTALLA) return;
        if (res != RESULT_OK || d == null) { PantallaService.aviso = "No se ha compartido la pantalla."; return; }
        Intent s = new Intent(this, PantallaService.class).setData(enlace).putExtra("res", res).putExtra("datos", d);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(s); else startService(s);
        PantallaService.aviso = "Conectando…";
    }

    private boolean nueva() {
        try {
            return enlace != null && Integer.parseInt(enlace.getQueryParameter("v")) > getPackageManager().getPackageInfo(getPackageName(), 0).versionCode;
        } catch (Exception e) { return false; }
    }

    private final Runnable mirar = new Runnable() {
        public void run() {
            String n = enlace == null ? null : enlace.getQueryParameter("n");
            String t = (PantallaService.activo
                ? "Compartiendo la pantalla con " + (n == null ? "cam-ui" : n) + ".\n\n" + PantallaService.estado
                    + "\n\nYa puedes ir a la app que quieras enseñar."
                : (PantallaService.aviso.isEmpty() ? "" : PantallaService.aviso + "\n\n")
                    + (enlace != null ? "" : "Para compartir la pantalla de este móvil, abre en el navegador la página de cam-ui "
                        + "(la del código QR) y toca «Compartir la pantalla»."));
            if (nueva()) t += "\n\nHay una versión nueva de esta app: descárgala en la página de cam-ui.";
            if (!t.contentEquals(texto.getText())) texto.setText(t);
            String b = PantallaService.activo ? "Detener" : "Compartir la pantalla";
            if (!b.contentEquals(boton.getText())) boton.setText(b);
            boton.setVisibility(PantallaService.activo || enlace != null ? 0 : 8);
            h.postDelayed(this, 500);
        }
    };

    @Override protected void onResume() { super.onResume(); h.post(mirar); }
    @Override protected void onPause() { h.removeCallbacks(mirar); super.onPause(); }
}
