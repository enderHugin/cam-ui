// MainActivity.java
package io.github.enderhugin.camui.pantalla;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayList;
import org.json.JSONObject;

/** La lista de los cam-ui de la red (los conocidos, y los nuevos que se vean), para compartir la pantalla con
 *  un toque. También se abre desde la página del móvil de cam-ui con
 *  camui://pantalla?b=...&s=...&f=...&n=...&q=...&k=... (y entonces ese cam-ui queda en la lista). */
public class MainActivity extends Activity {
    private static final int PERMISOS = 1, PANTALLA = 2, PERMISOS_CAMARA = 3;
    private static final int VERDE = 0xff37c871, GRIS = 0xff9a9a9a, TARJETA = 0x22888888, CLARO = 0xfff0f0f0;

    private static Uri enlace;            // lo que se comparte, o lo último que se compartió
    private static boolean deLista;       // ... y si su cam-ui está en la lista (si no, tiene su propio botón)
    private static Lista lista;

    private TextView texto, titulo;
    private Button boton, nueva, permitir, refrescar;
    private TextView textoCamara;
    private LinearLayout bloqueCamara;
    private android.widget.ImageView vista; // lo que manda la cámara
    private byte[] vistaDe;
    private static Red.Pc paraCamara;       // a quién, mientras Android pregunta
    private static boolean retomada;
    private LinearLayout filas;
    private String pintado = "";
    private int dp;
    private AlertDialog ventana;
    private volatile boolean pidiendo;    // hay una pregunta a un cam-ui en marcha
    private final Handler h = new Handler();

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        if (lista == null) lista = new Lista(getApplicationContext());
        dp = Math.max(1, Math.round(getResources().getDisplayMetrics().density));
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(18 * dp, 24 * dp, 18 * dp, 24 * dp);
        TextView esta = letras("cam-ui pantalla · versión " + Actualizar.nombreDeEsta(this), 14, GRIS);
        esta.setGravity(Gravity.CENTER);
        l.addView(esta, sitio(-1, 0));
        texto = letras("", 17, CLARO);
        texto.setGravity(Gravity.CENTER);
        l.addView(texto, sitio(-1, 10));
        boton = new Button(this);
        LinearLayout.LayoutParams lb = sitio(-2, 14);
        lb.gravity = Gravity.CENTER_HORIZONTAL;
        l.addView(boton, lb);
        bloqueCamara = new LinearLayout(this);
        bloqueCamara.setOrientation(LinearLayout.VERTICAL);
        textoCamara = letras("", 17, CLARO);
        textoCamara.setGravity(Gravity.CENTER);
        bloqueCamara.addView(textoCamara, sitio(-1, 0));
        vista = new android.widget.ImageView(this);
        vista.setAdjustViewBounds(true);
        LinearLayout.LayoutParams lv = new LinearLayout.LayoutParams(-1, 170 * dp);
        lv.topMargin = 8 * dp;
        bloqueCamara.addView(vista, lv);
        LinearLayout bc = new LinearLayout(this);
        bc.addView(accion("Detener la cámara", v -> startService(new Intent(this, CamaraService.class).setAction("parar"))), new LinearLayout.LayoutParams(0, -2, 1));
        bc.addView(accion("Cambiar de cámara", v -> {
            getSharedPreferences("ajustes", MODE_PRIVATE).edit().putBoolean("frontal", !CamaraService.frontal(this)).apply();
            startService(new Intent(this, CamaraService.class).setAction("cambiar"));
        }), new LinearLayout.LayoutParams(0, -2, 1));
        bloqueCamara.addView(bc, sitio(-1, 4));
        bloqueCamara.setVisibility(View.GONE);
        l.addView(bloqueCamara, sitio(-1, 14));
        nueva = accion("Actualizar esta app", v -> {
            if (Web.TIENDA) web("https://play.google.com/store/apps/details?id=" + getPackageName());
            else if (PantallaService.activo || CamaraService.activo) aviso("Deja antes de compartir.");
            else Actualizar.ahora(getApplicationContext());
        });
        LinearLayout.LayoutParams ln = sitio(-2, 14);
        ln.gravity = Gravity.CENTER_HORIZONTAL;
        nueva.setVisibility(View.GONE);
        l.addView(nueva, ln);
        permitir = accion("Dar permiso para actualizarse sola", v -> {
            aviso("Activa «Permitir de esta fuente» y vuelve atrás. Solo hace falta una vez.");
            try { startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName()))); }
            catch (Exception e) { aviso("Este Android no tiene ese ajuste: te preguntará al actualizar."); }
        });
        LinearLayout.LayoutParams lp = sitio(-2, 6);
        lp.gravity = Gravity.CENTER_HORIZONTAL;
        permitir.setVisibility(View.GONE);
        l.addView(permitir, lp);
        titulo = letras("", 20, CLARO);
        l.addView(titulo, sitio(-1, 18));
        filas = new LinearLayout(this);
        filas.setOrientation(LinearLayout.VERTICAL);
        l.addView(filas, sitio(-1, 0));
        LinearLayout bus = new LinearLayout(this);
        refrescar = accion("↻ Refrescar", v -> { lista.refrescar(); pintar(); });
        bus.addView(refrescar, new LinearLayout.LayoutParams(0, -2, 1));
        bus.addView(accion("Añadir a mano", v -> aMano()), new LinearLayout.LayoutParams(0, -2, 1));
        l.addView(bus, sitio(-1, 10));
        final SharedPreferences pr = getSharedPreferences("ajustes", MODE_PRIVATE);
        PantallaService.girar = pr.getBoolean("girar", true);
        CheckBox g = new CheckBox(this);
        g.setText("Girar la imagen según cómo sujetes el móvil, aunque la app que enseñas no gire (videollamadas)");
        g.setChecked(PantallaService.girar);
        g.setOnCheckedChangeListener((v, si) -> { PantallaService.girar = si; pr.edit().putBoolean("girar", si).apply(); });
        l.addView(g, sitio(-1, 24));
        CheckBox mi = new CheckBox(this);
        mi.setText("Con la cámara, mandar también el sonido del micrófono");
        mi.setChecked(CamaraService.micro(this));
        mi.setOnCheckedChangeListener((v, si) -> {
            pr.edit().putBoolean("micro", si).apply();
            if (CamaraService.activo) aviso("Valdrá la próxima vez que compartas la cámara.");
        });
        l.addView(mi, sitio(-1, 12));
        CheckBox a = new CheckBox(this);
        a.setText(Build.VERSION.SDK_INT >= 31 ? "Que esta app se actualice sola, cuando no la estés usando"
            : "Avisar cuando haya una versión nueva de esta app");
        a.setChecked(Actualizar.sola(this));
        a.setOnCheckedChangeListener((v, si) -> { pr.edit().putBoolean("sola", si).apply(); Actualizar.programar(this); });
        if (!Web.TIENDA) l.addView(a, sitio(-1, 12));
        l.addView(accion("Privacidad", v -> web("https://enderhugin.github.io/cam-ui/privacidad/")), sitio(-2, 12));
        Actualizar.programar(this);
        ScrollView s = new ScrollView(this);
        s.addView(l);
        bordes(s);
        setContentView(s);
        boton.setOnClickListener(v -> {
            if (PantallaService.activo) startService(new Intent(this, PantallaService.class).setAction("parar"));
            else if (PantallaService.pendiente(this) != null) seguir();
            else empezar();
        });
        if (b == null) abrir(getIntent());
    }

    /** Desde Android 15 la app llega hasta los bordes: que nada quede debajo de la hora ni de los botones de Android. */
    static void bordes(View s) {
        if (Build.VERSION.SDK_INT >= 35) s.setOnApplyWindowInsetsListener((v, w) -> {
            android.graphics.Insets m = w.getInsets(android.view.WindowInsets.Type.systemBars() | android.view.WindowInsets.Type.displayCutout());
            v.setPadding(m.left, m.top, m.right, m.bottom);
            return android.view.WindowInsets.CONSUMED;
        });
    }

    // ---- piezas de la pantalla --

    private LinearLayout.LayoutParams sitio(int ancho, int arriba) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(ancho, -2);
        p.topMargin = arriba * dp;
        return p;
    }

    private TextView letras(String t, int tam, int color) {
        TextView v = new TextView(this);
        v.setText(t);
        v.setTextSize(tam);
        if (color != 0) v.setTextColor(color);
        return v;
    }

    private Button accion(String t, View.OnClickListener q) {
        Button b = new Button(this);
        b.setText(t);
        b.setAllCaps(false);
        b.setOnClickListener(q);
        return b;
    }

    /** Arriba, hasta que haya otra cosa que decir. */
    private void decir(String t) { if (!PantallaService.activo) PantallaService.aviso = t; }

    private void aviso(String t) { Toast.makeText(this, t, Toast.LENGTH_LONG).show(); }

    private void web(String u) {
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(u)).addCategory(Intent.CATEGORY_BROWSABLE)); }
        catch (Exception e) { aviso("No hay navegador para abrir " + u); }
    }

    // ---- la lista --

    private void pintar() {
        ArrayList<Red.Pc> pcs = new ArrayList<>(lista.ver());
        // primero los conocidos, y de ellos los encendidos
        java.util.Collections.sort(pcs, (x, y) -> orden(x) != orden(y) ? orden(x) - orden(y) : x.nombre.compareToIgnoreCase(y.nombre));
        boolean activo = PantallaService.activo;
        StringBuilder f = new StringBuilder().append(activo).append(CamaraService.activo).append(lista.buscando());
        int app = 0;
        for (Red.Pc p : pcs) {
            f.append('|').append(p.id).append(p.nombre).append(p.conocido()).append(lista.encendido(p)).append(p.host).append(p.pack);
            if (lista.encendido(p) && !Web.TIENDA) app = Math.max(app, p.app); // (los PC dicen la de la web, no la de Google Play)
        }
        if (!Web.TIENDA) try { app = Math.max(app, Integer.parseInt(enlace.getQueryParameter("v"))); } catch (Exception e) { }
        app = Math.max(app, Actualizar.hay);
        boolean falta = Build.VERSION.SDK_INT >= 31 && Actualizar.sola(this) && !Actualizar.permiso(this);
        f.append(app).append(falta).append(lista.afondo);
        if (f.toString().equals(pintado)) return; // (si nada cambia no se toca: se podría estar pulsando un botón)
        pintado = f.toString();
        nueva.setVisibility(app > Actualizar.version(this) ? View.VISIBLE : View.GONE);
        if (Web.TIENDA) nueva.setText("Hay una versión nueva" + (Actualizar.nombre.isEmpty() ? "" : " (" + Actualizar.nombre + ")") + ": abrir Google Play");
        permitir.setVisibility(falta ? View.VISIBLE : View.GONE);
        titulo.setText("Los cam-ui de tu red");
        refrescar.setText(lista.afondo ? "Mirando tu red…" : "↻ Refrescar");
        refrescar.setEnabled(!lista.afondo);
        filas.removeAllViews();
        for (Red.Pc p : pcs) filas.addView(fila(p, activo), sitio(-1, 12));
        if (pcs.isEmpty()) filas.addView(letras(lista.buscando() ? "Buscando…"
            : "No se ve ninguno. En el PC tiene que estar abierto cam-ui (pack 76 o más nuevo) con «Cámara del móvil» activada, "
              + "y el móvil, en la misma wifi. Sigo buscando.", 15, GRIS), sitio(-1, 12));
    }

    private int orden(Red.Pc p) { return (p.conocido() ? 0 : 2) + (lista.encendido(p) ? 0 : 1); }

    private View fila(final Red.Pc p, boolean activo) {
        boolean si = lista.encendido(p);
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setPadding(14 * dp, 12 * dp, 14 * dp, 12 * dp);
        GradientDrawable fondo = new GradientDrawable();
        fondo.setColor(TARJETA);
        fondo.setCornerRadius(12 * dp);
        c.setBackground(fondo);
        c.addView(letras(p.nombre, 18, CLARO));
        c.addView(letras(si ? (p.id.isEmpty() ? "● Encendido" : "● Encendido · pack " + p.pack) + (p.conocido() ? "" : " · " + p.host)
            : lista.buscando() ? "○ Buscando…" : "○ No responde (cerrado, apagado o en otra red)", 14, si ? VERDE : GRIS), sitio(-1, 2));
        LinearLayout uno = new LinearLayout(this);
        if (p.id.isEmpty()) {
            c.addView(letras("Es un cam-ui antiguo, y esta app no se entiende con él. En ese PC: Ayuda → Buscar actualizaciones…", 14, CLARO), sitio(-1, 6));
            return c;
        }
        if (!p.conocido()) {
            uno.addView(accion("Conectar", v -> conectar(p)));
            c.addView(uno, sitio(-1, 6));
            return c;
        }
        if (si && !activo) uno.addView(accion("Compartir la pantalla", v -> compartir(p)), new LinearLayout.LayoutParams(0, -2, 1));
        if (si && p.pack >= 80 && !CamaraService.activo) uno.addView(accion("Compartir la cámara", v -> compartirCamara(p)), new LinearLayout.LayoutParams(0, -2, 1));
        if (uno.getChildCount() > 0) c.addView(uno, sitio(-1, 6));
        LinearLayout dos = new LinearLayout(this);
        if (si && p.pack >= 79) {
            LinearLayout sin = new LinearLayout(this);
            sin.addView(accion("Sincronizar", v -> sincronizar(p)), new LinearLayout.LayoutParams(0, -2, 1));
            c.addView(sin, sitio(-1, 2));
        }
        if (si) {
            if (p.pack < 80) dos.addView(accion("Cámara", v -> camara(p)), new LinearLayout.LayoutParams(0, -2, 1));
            dos.addView(accion("Ver", v -> {
                if (p.ver > 0) web("http://" + p.host + ":" + p.ver + "/");
                else aviso("Para verlo desde aquí, enciende «En la red» en ese cam-ui.");
            }), new LinearLayout.LayoutParams(0, -2, 1));
        }
        dos.addView(accion("Olvidar", v -> ventana = new AlertDialog.Builder(this).setTitle("¿Olvidar «" + p.nombre + "»?")
            .setMessage("Para volver a conectarte habrá que decir otra vez que sí en ese PC.")
            .setPositiveButton("Olvidarlo", (d, w) -> { lista.olvidar(p); pintar(); }).setNegativeButton("Cancelar", null).show()),
            new LinearLayout.LayoutParams(si ? 0 : -2, -2, si ? 1 : 0));
        c.addView(dos, sitio(-1, 2));
        return c;
    }

    /** Por si no sale solo: el nombre o la IP del PC. */
    private void aMano() {
        final android.widget.EditText e = new android.widget.EditText(this);
        e.setSingleLine(true);
        e.setHint("mi-pc, o 192.168.1.30");
        e.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        ventana = new AlertDialog.Builder(this).setTitle("Añadir un PC a mano")
            .setMessage("El nombre del PC en la red, o su IP. cam-ui tiene que estar abierto en él.").setView(e)
            .setPositiveButton("Buscar", (d, w) -> {
                final String t = e.getText().toString();
                decir("Buscando «" + t.trim() + "»…");
                new Thread(() -> {
                    final boolean si = lista.aMano(t);
                    runOnUiThread(() -> { decir(si ? "" : "En «" + t.trim() + "» no contesta ningún cam-ui. Mira que esté abierto, que los dos estén en la misma red, "
                        + "y que el cortafuegos de ese PC lo permita."); pintar(); });
                }, "a mano").start();
            }).setNegativeButton("Cancelar", null).show();
    }

    private interface Trabajo { void hacer() throws Exception; }

    /** Pregunta algo a un cam-ui sin parar la pantalla. */
    private void aparte(final Trabajo t) {
        if (pidiendo) return;
        pidiendo = Actualizar.hablando = true;
        new Thread(() -> {
            try { t.hacer(); }
            catch (Exception e) {
                String m = e.getMessage();
                boolean red = e instanceof java.net.SocketException || e instanceof java.net.SocketTimeoutException || e instanceof javax.net.ssl.SSLException;
                runOnUiThread(() -> { cerrar(); decir(red || m == null ? "Ese cam-ui no contesta ahora mismo. Prueba otra vez." : m); });
            } finally { pidiendo = Actualizar.hablando = false; }
        }, "pedir").start();
    }

    /** Como sale en la página del móvil, para que sea el mismo en los dos sitios. */
    private static String movil() { return "Android · " + Build.MODEL; }

    private void cerrar() { if (ventana != null) { try { ventana.dismiss(); } catch (Exception e) { } ventana = null; } }

    /** La primera vez: el mismo código en los dos, y en el PC se dice que sí. */
    private void conectar(final Red.Pc p) {
        if (!pidiendo) decir("Llamando a «" + p.nombre + "»…");
        aparte(() -> {
            final Red.Pc q = new Red.Pc(); // (la búsqueda sigue: que no cambie a medias)
            q.id = p.id; q.nombre = p.nombre; q.host = p.host; q.puerto = p.puerto;
            final Red.Pareja e = new Red.Pareja(q, movil());
            final boolean[] fuera = new boolean[1];
            runOnUiThread(() -> {
                if (isFinishing()) { fuera[0] = true; return; }
                cerrar();
                decir("");
                TextView t = letras(e.codigo.substring(0, 3) + " " + e.codigo.substring(3), 40, CLARO);
                t.setGravity(Gravity.CENTER);
                t.setPadding(0, 16 * dp, 0, 8 * dp);
                ventana = new AlertDialog.Builder(this).setTitle("Di que sí en «" + p.nombre + "»")
                    .setMessage("En la pantalla de ese PC ha salido una ventana. Si pone este mismo código, pulsa allí «Permitir». Solo hace falta esta vez.")
                    .setView(t).setNegativeButton("Cancelar", (d, w) -> fuera[0] = true).setCancelable(false).show();
            });
            String r = "espera";
            int fallos = 0;
            while ("espera".equals(r) && !fuera[0] && !isFinishing()) {
                Thread.sleep(1000);
                try { r = e.mirar(); fallos = 0; } catch (java.io.IOException x) { if (++fallos > 5) throw x; }
            }
            if (fuera[0] || isFinishing()) return;
            final String fin = r;
            if ("si".equals(fin)) lista.recordar(q);
            runOnUiThread(() -> {
                cerrar();
                decir("si".equals(fin) ? "Conectado con «" + q.nombre + "». Ya no hará falta repetirlo."
                    : "no".equals(fin) ? "En ese PC han dicho que no." : "No ha contestado nadie en ese PC. Prueba otra vez.");
                pintar();
            });
        });
    }

    private void sinPermiso(Red.Pc p) {
        lista.olvidar(p);
        runOnUiThread(() -> { pintar(); decir("«" + p.nombre + "» ya no se acuerda de este móvil: toca «Conectar» para volver a entrar."); });
    }

    private void compartir(final Red.Pc p) {
        if (!pidiendo) decir("Conectando con «" + p.nombre + "»…");
        aparte(() -> {
            JSONObject r = Red.conexion(p, movil(), false);
            if (r == null) { sinPermiso(p); return; }
            final Uri u = new Uri.Builder().scheme("camui").authority("pantalla").appendQueryParameter("b", p.base())
                .appendQueryParameter("s", r.getString("sid")).appendQueryParameter("f", r.getString("fp")).appendQueryParameter("c", p.ca)
                .appendQueryParameter("n", p.nombre).appendQueryParameter("q", "auto").build();
            runOnUiThread(() -> { enlace = u; deLista = true; PantallaService.aviso = ""; empezar(); });
        });
    }

    /** Este móvil hace de claqueta: ese PC abre «Sincronizar», y aquí sale lo que hay que enseñar a las cámaras. */
    private void sincronizar(final Red.Pc p) {
        if (pidiendo) return;
        decir("Abriendo «Sincronizar» en «" + p.nombre + "»…");
        aparte(() -> {
            JSONObject r = Red.conexion(p, movil(), "sync");
            if (r == null) { sinPermiso(p); return; }
            final String u = p.base() + r.getString("path"), fp = r.getString("fp");
            runOnUiThread(() -> {
                decir("");
                startActivity(new Intent(this, Claqueta.class).putExtra("u", u).putExtra("fp", fp));
            });
        });
    }

    /** La cámara de este móvil, desde la propia app: sigue al cambiar de app y con el móvil apagado. */
    private void compartirCamara(final Red.Pc p) {
        if (pidiendo) return;
        paraCamara = p;
        ArrayList<String> faltan = new ArrayList<>();
        falta(faltan, Manifest.permission.CAMERA);
        if (CamaraService.micro(this)) falta(faltan, Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33) falta(faltan, Manifest.permission.POST_NOTIFICATIONS);
        if (faltan.isEmpty()) { empezarCamara(); return; }
        Actualizar.preguntando = true;
        requestPermissions(faltan.toArray(new String[0]), PERMISOS_CAMARA);
    }

    private void empezarCamara() {
        final Red.Pc p = paraCamara;
        if (p == null) return;
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            decir("Sin permiso para la cámara no se puede. Si Android ya no pregunta: Ajustes → Aplicaciones → cam-ui pantalla → Permisos.");
            return;
        }
        aparte(() -> {
            JSONObject r = Red.conexion(p, movil(), "camera");
            if (r == null) { sinPermiso(p); return; }
            final Uri u = new Uri.Builder().scheme("camui").authority("camara").appendQueryParameter("b", p.base())
                .appendQueryParameter("s", r.getString("sid")).appendQueryParameter("f", r.getString("fp")).appendQueryParameter("c", p.ca)
                .appendQueryParameter("n", p.nombre).build();
            runOnUiThread(() -> {
                if (isFinishing()) return;
                Intent s = new Intent(this, CamaraService.class).setAction("empezar").setData(u);
                if (Build.VERSION.SDK_INT >= 26) startForegroundService(s); else startService(s);
            });
        });
    }

    /** Si algo cerró la app con la cámara en marcha: sigue ella sola al abrirla (no hay que decir que sí otra vez). */
    private void retomarCamara() {
        if (retomada) return;
        retomada = true;
        Uri u = CamaraService.pendiente(this);
        if (u == null || CamaraService.activo) return;
        for (Red.Pc p : lista.ver()) if (p.conocido() && p.ca.equals(u.getQueryParameter("c"))) { compartirCamara(p); return; }
    }

    private void camara(final Red.Pc p) {
        if (!pidiendo) decir("");
        aparte(() -> {
            JSONObject r = Red.conexion(p, movil(), true);
            if (r == null) { sinPermiso(p); return; }
            final String u = p.base() + r.getString("path");
            runOnUiThread(() -> web(u));
        });
    }

    /** Un enlace de la página de cam-ui, ya aceptado: ese móvil ya tiene permiso, así que se recuerda. */
    private void recordar(final Uri u) {
        final String k = u.getQueryParameter("k");
        if (k == null || !k.matches("[A-Za-z0-9_-]{16,64}")) return;
        new Thread(() -> {
            try {
                Uri b = Uri.parse(u.getQueryParameter("b"));
                Red.Pc p = new Red.Pc();
                p.host = b.getHost();
                p.puerto = b.getPort() > 0 ? b.getPort() : 443;
                Red.saludar(p, u.getQueryParameter("f"), 6000);
                p.clave = k;
                lista.recordar(p);
                deLista = true;
            } catch (Exception e) { android.util.Log.i("camui", "recordar: " + e); }
        }, "recordar").start();
    }

    // ---- compartir --

    @Override protected void onNewIntent(Intent i) { super.onNewIntent(i); abrir(i); }

    /** Lo que se cortó (se apagó la pantalla, se fue la wifi…): otra vez con el mismo PC. */
    private void seguir() {
        Uri u = PantallaService.pendiente(this);
        if (u == null || PantallaService.activo) return;
        for (Red.Pc p : lista.ver())
            if (p.conocido() && (p.ca.equals(u.getQueryParameter("c")) || p.base().equals(u.getQueryParameter("b")))) { compartir(p); return; }
        enlace = u;
        deLista = false;
        empezar();
    }

    private void abrir(Intent i) {
        Uri u = i == null ? null : i.getData();
        // (si se reabre desde «recientes», Android repite el enlace de la otra vez: no se empieza solo)
        if (i == null || (i.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return;
        if ("seguir".equals(i.getAction())) { seguir(); return; }
        if (u == null) return;
        enlace = u;
        deLista = false;
        PantallaService.aviso = "";
        empezar();
    }

    private void empezar() {
        if (enlace == null) return;
        Actualizar.preguntando = true; // (que no se actualice mientras Android pregunta)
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
    @Override public void onRequestPermissionsResult(int r, String[] p, int[] g) {
        if (r == PERMISOS) pedirPantalla();
        if (r == PERMISOS_CAMARA) { Actualizar.preguntando = false; empezarCamara(); }
    }

    private void pedirPantalla() {
        MediaProjectionManager m = (MediaProjectionManager) getSystemService(Context.MEDIA_PROJECTION_SERVICE);
        // Android 14 o más nuevo propondría compartir una sola app: aquí, la pantalla entera
        startActivityForResult(Build.VERSION.SDK_INT >= 34
            ? m.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
            : m.createScreenCaptureIntent(), PANTALLA);
    }

    @Override protected void onActivityResult(int r, int res, Intent d) {
        if (r != PANTALLA) return;
        Actualizar.preguntando = false;
        if (res != RESULT_OK || d == null || enlace == null) { PantallaService.aviso = "No se ha compartido la pantalla."; return; }
        if (!deLista) recordar(enlace);
        Intent s = new Intent(this, PantallaService.class).setData(enlace).putExtra("res", res).putExtra("datos", d);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(s); else startService(s);
        PantallaService.aviso = "Conectando…";
    }

    private final Runnable mirar = new Runnable() {
        public void run() {
            boolean activo = PantallaService.activo;
            if (!Actualizar.estado.isEmpty()) { decir(Actualizar.estado); Actualizar.estado = ""; }
            String n = enlace == null ? null : enlace.getQueryParameter("n");
            String t = activo
                ? "Compartiendo la pantalla con " + (n == null ? "cam-ui" : n) + ".\n\n" + PantallaService.estado
                    + "\n\nYa puedes ir a la app que quieras enseñar."
                : PantallaService.aviso;
            if (!t.contentEquals(texto.getText())) texto.setText(t);
            texto.setVisibility(t.isEmpty() ? View.GONE : View.VISIBLE);
            Uri antes = activo ? null : PantallaService.pendiente(MainActivity.this);
            String b = activo ? "Detener" : antes != null
                ? "Seguir compartiendo" + (antes.getQueryParameter("n") == null ? "" : " con " + antes.getQueryParameter("n")) : "Compartir la pantalla";
            if (!b.contentEquals(boton.getText())) boton.setText(b);
            boton.setVisibility(activo || antes != null || (enlace != null && !deLista) ? View.VISIBLE : View.GONE);
            boolean cam = CamaraService.activo;
            String c = cam ? "Compartiendo la cámara" + (CamaraService.enlace == null ? "" : " con " + CamaraService.enlace.getQueryParameter("n"))
                + ".\n\n" + CamaraService.estado + "\n\nSigue aunque cambies de app o apagues la pantalla." : CamaraService.aviso;
            if (!c.contentEquals(textoCamara.getText())) textoCamara.setText(c);
            bloqueCamara.setVisibility(c.isEmpty() ? View.GONE : View.VISIBLE);
            for (int i = 1; i < bloqueCamara.getChildCount(); i++) bloqueCamara.getChildAt(i).setVisibility(cam ? View.VISIBLE : View.GONE);
            byte[] j = cam ? CamaraService.ultima : null;
            if (j != vistaDe) {
                vistaDe = j;
                android.graphics.BitmapFactory.Options o = new android.graphics.BitmapFactory.Options();
                o.inSampleSize = 2;
                vista.setImageBitmap(j == null ? null : android.graphics.BitmapFactory.decodeByteArray(j, 0, j.length, o));
            }
            pintar();
            h.postDelayed(this, cam ? 200 : 500);
        }
    };

    @Override protected void onStart() { super.onStart(); Actualizar.aLaVista = true; Actualizar.preguntar(getApplicationContext()); }
    @Override protected void onStop() { Actualizar.aLaVista = false; Actualizar.alSalir(this); super.onStop(); }
    @Override protected void onResume() { super.onResume(); lista.buscar(true); h.post(mirar); retomarCamara(); }
    @Override protected void onPause() { h.removeCallbacks(mirar); lista.buscar(false); super.onPause(); }
    @Override protected void onDestroy() { Actualizar.preguntando = false; cerrar(); super.onDestroy(); }
}
