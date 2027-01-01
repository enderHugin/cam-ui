// Actualizar.java
package io.github.enderhugin.camui.pantalla;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import org.json.JSONObject;

/** (1.3) La app se pone al día sola. Un par de veces al día mira en la web de cam-ui si hay otra versión; si la
 *  hay, la instala cuando no se está usando ni compartiendo. Desde Android 12, sin preguntar nada (con el
 *  permiso de instalar, que se da una vez); en los anteriores, Android siempre pide confirmarlo.
 *  Que la nueva sea nuestra lo comprueba Android: solo deja poner encima una firmada con la misma clave.
 *  (1.6) La de Google Play (Web.TIENDA) no instala nada: la pone al día Google Play. Solo mira en la web, al abrirse,
 *  cuál es la última que hay allí (cam-ui-google-play.json), para decirlo y abrir su ficha. */
public final class Actualizar extends JobService {
    private static final String CANAL = "versiones";
    private static final int CADA_DIA = 1, AL_SALIR = 2, AVISO = 7;

    static volatile int hay;              // la versión nueva que hay en la web (0: ninguna, o no se sabe)
    static volatile String nombre = "";
    static volatile String estado = "";   // lo que hay que enseñar, si se ha pedido con el botón
    static volatile boolean aLaVista;     // la app está en la pantalla
    static volatile boolean hablando;     // ... o a medias con un cam-ui (emparejándose)
    static volatile boolean preguntando;  // ... o Android está preguntando si se comparte
    private static volatile boolean enMarcha;

    static int version(Context c) {
        try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionCode; } catch (Exception e) { return 0; }
    }

    static String nombreDeEsta(Context c) {
        try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; } catch (Exception e) { return ""; }
    }

    static boolean sola(Context c) { return !Web.TIENDA && c.getSharedPreferences("ajustes", MODE_PRIVATE).getBoolean("sola", true); }

    /** ¿Tiene el permiso de instalar (Ajustes de Android)? */
    static boolean permiso(Context c) { return Web.TIENDA || Build.VERSION.SDK_INT < 26 || c.getPackageManager().canRequestPackageInstalls(); }

    private static boolean libre() { return !aLaVista && !hablando && !preguntando && !PantallaService.activo && !CamaraService.activo; }

    // ---- cuándo --

    /** Se llama al abrir la app, y después de cada actualización. */
    static void programar(Context c) {
        if (Web.TIENDA) return;
        JobScheduler j = (JobScheduler) c.getSystemService(JOB_SCHEDULER_SERVICE);
        if (!sola(c)) { j.cancel(CADA_DIA); j.cancel(AL_SALIR); return; }
        for (JobInfo i : j.getAllPendingJobs()) if (i.getId() == CADA_DIA) return;
        j.schedule(new JobInfo.Builder(CADA_DIA, new ComponentName(c, Actualizar.class)).setPeriodic(12 * 3600 * 1000L)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build());
    }

    /** La app deja de verse, o de compartir: si hay una versión nueva, dentro de un momento es buen momento. */
    static void alSalir(Context c) {
        if (hay <= version(c) || !sola(c)) return;
        ((JobScheduler) c.getSystemService(JOB_SCHEDULER_SERVICE)).schedule(new JobInfo.Builder(AL_SALIR, new ComponentName(c, Actualizar.class))
            .setMinimumLatency(10000).setOverrideDeadline(60000).build());
    }

    @Override public boolean onStartJob(final JobParameters p) {
        new Thread(() -> {
            try { mirar(this, false); } catch (Exception e) { Log.i("camui", "actualizar: " + e); }
            jobFinished(p, false);
        }, "actualizar").start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters p) { return false; }

    /** Solo mirar si hay otra (al abrir la app). */
    static void preguntar(final Context c) {
        if (!Web.TIENDA && !sola(c)) return;
        new Thread(() -> { try { queHay(c); } catch (Exception e) { Log.i("camui", "¿hay otra versión? " + e); } }, "version").start();
    }

    /** El botón. */
    static void ahora(final Context c) {
        if (enMarcha || Web.TIENDA) return;
        estado = "Descargando la versión nueva…";
        new Thread(() -> {
            try { mirar(c, true); }
            catch (Exception e) {
                Log.w("camui", "actualizar", e);
                estado = "No se ha podido actualizar: " + (e instanceof Fallo ? e.getMessage() : "no se llega a la web de cam-ui") + ".";
            }
        }, "actualizar").start();
    }

    // ---- hacerlo --

    private static final class Fallo extends IOException { Fallo(String m) { super(m); } }

    /** (por wifi, una conexión puede perderse sin más: tres intentos) */
    private static byte[] bajar(String que, int max) throws IOException {
        for (int k = 1; ; k++) {
            try { return bajar1(que, max); }
            catch (Fallo e) { throw e; }
            catch (IOException e) { if (k == 3) throw e; try { Thread.sleep(1000 * k); } catch (InterruptedException x) { throw e; } }
        }
    }

    private static byte[] bajar1(String que, int max) throws IOException {
        HttpURLConnection h = (HttpURLConnection) new URL(Web.BASE + que + "?t=" + System.currentTimeMillis()).openConnection();
        h.setConnectTimeout(8000);
        h.setReadTimeout(20000);
        h.setUseCaches(false);
        try {
            if (h.getResponseCode() != 200) throw new IOException("la web contesta " + h.getResponseCode());
            ByteArrayOutputStream r = new ByteArrayOutputStream();
            try (InputStream in = h.getInputStream()) {
                byte[] b = new byte[16384];
                for (int n; (n = in.read(b)) >= 0; ) { r.write(b, 0, n); if (r.size() > max) throw new Fallo("lo descargado no es lo que tiene que ser"); }
            }
            return r.toByteArray();
        } finally { h.disconnect(); }
    }

    private static JSONObject queHay(Context c) throws Exception {
        JSONObject j = new JSONObject(new String(bajar(Web.TIENDA ? "cam-ui-google-play.json" : "cam-ui-pantalla.json", 4096), "UTF-8"));
        nombre = j.optString("nombre").replaceAll("[^0-9A-Za-z. ]", "");
        hay = j.getInt("version") > version(c) ? j.getInt("version") : 0;
        return j;
    }

    private static synchronized void mirar(Context c, boolean pedido) throws Exception {
        enMarcha = true;
        try {
            JSONObject j = queHay(c);
            if (hay == 0) { if (pedido) estado = "Ya tienes la última versión."; return; }
            if (!pedido) {
                if (!sola(c) || !libre()) return; // (se volverá a mirar al salir, y dentro de unas horas)
                if (Build.VERSION.SDK_INT < 31 || !permiso(c)) { avisar(c, "Hay una versión nueva (" + nombre + ")", "Toca para actualizar cam-ui pantalla.", hay); return; }
            }
            byte[] d = bajar("cam-ui-pantalla.apk", j.getInt("tam"));
            if (d.length != j.getInt("tam") || !Confianza.sha256(d).equals(j.getString("sha256"))) throw new Fallo("lo descargado no coincide con su huella");
            if (!pedido && !libre()) return;
            if (pedido) estado = "Instalando la versión " + nombre + "… La app se cerrará un momento: vuelve a abrirla.";
            instalar(c, d);
        } finally { enMarcha = false; }
    }

    private static void instalar(Context c, byte[] d) throws IOException {
        PackageInstaller pi = c.getPackageManager().getPackageInstaller();
        for (PackageInstaller.SessionInfo v : pi.getMySessions()) try { pi.abandonSession(v.getSessionId()); } catch (Exception e) { }
        PackageInstaller.SessionParams q = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        q.setAppPackageName(c.getPackageName());
        q.setSize(d.length);
        if (Build.VERSION.SDK_INT >= 31) q.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        int id = pi.createSession(q);
        try (PackageInstaller.Session s = pi.openSession(id)) {
            try (OutputStream o = s.openWrite("app", 0, d.length)) { o.write(d); s.fsync(o); }
            // (Android rellena el aviso con lo que ha pasado: por eso tiene que poder cambiarse)
            s.commit(PendingIntent.getBroadcast(c, id, new Intent(c, Resultado.class),
                PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0)).getIntentSender());
        }
    }

    /** Un aviso de Android, una vez por versión. */
    private static void avisar(Context c, String titulo, String t, int v) {
        android.content.SharedPreferences pr = c.getSharedPreferences("ajustes", MODE_PRIVATE);
        if (pr.getInt("avisada", 0) >= v) return;
        pr.edit().putInt("avisada", v).apply();
        NotificationManager nm = (NotificationManager) c.getSystemService(NOTIFICATION_SERVICE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CANAL, "Versiones nuevas", NotificationManager.IMPORTANCE_LOW));
            b = new Notification.Builder(c, CANAL);
        } else b = new Notification.Builder(c);
        nm.notify(AVISO, b.setSmallIcon(android.R.drawable.stat_sys_download_done).setContentTitle(titulo).setContentText(t).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(c, AVISO, new Intent(c, MainActivity.class), PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE)).build());
    }

    /** Lo que contesta Android al instalar, y cuando la app ya es la nueva. */
    public static final class Resultado extends BroadcastReceiver {
        @Override public void onReceive(Context c, Intent i) {
            if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(i.getAction())) {
                programar(c);
                c.getSharedPreferences("ajustes", MODE_PRIVATE).edit().putInt("avisada", 0).apply();
                avisar(c, "cam-ui pantalla se ha actualizado", "Ya tienes la versión " + nombreDeEsta(c) + ".", version(c));
                return;
            }
            int r = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            Log.i("camui", "instalar: " + r + " " + i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
            if (r == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent p = i.getParcelableExtra(Intent.EXTRA_INTENT);
                if (aLaVista && p != null) {
                    estado = "Android pregunta si quieres actualizarla: di que sí.";
                    c.startActivity(p.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                } else avisar(c, "Hay una versión nueva (" + nombre + ")", "Toca para actualizar cam-ui pantalla.", hay);
            } else if (r == PackageInstaller.STATUS_FAILURE_ABORTED) estado = "No se ha actualizado.";
            else if (r != PackageInstaller.STATUS_SUCCESS) estado = r == PackageInstaller.STATUS_FAILURE_CONFLICT || r == PackageInstaller.STATUS_FAILURE_INVALID
                ? "No se ha podido actualizar: Android no reconoce la versión descargada como de esta app."
                : "Android no ha dejado instalar la versión nueva.";
        }
    }
}
