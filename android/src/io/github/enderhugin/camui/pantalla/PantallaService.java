// PantallaService.java
package io.github.enderhugin.camui.pantalla;

import android.Manifest;
import android.annotation.TargetApi;
import android.app.Activity;
import android.app.KeyguardManager;
import android.os.PowerManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.graphics.PixelFormat;
import android.graphics.Point;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioPlaybackCaptureConfiguration;
import android.media.AudioRecord;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.view.Display;
import android.view.OrientationEventListener;
import java.io.ByteArrayOutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** Copia la pantalla (y el sonido de las apps, en Android 10 o más nuevo) y la manda a cam-ui. */
public class PantallaService extends Service {
    static volatile boolean activo = false;
    static volatile String estado = "", aviso = "";
    /** Girar la imagen según cómo se sujeta el móvil, aunque la app que se ve no gire (videollamadas). */
    static volatile boolean girar = true;

    private static final String T = "camui-pantalla", CANAL = "compartir";
    private static final int FPS = 20, A_LA_VEZ = 3, HZ = 48000;
    private static final int[] LADOS = { 1920, 1600, 1280, 960, 640 };

    private final Handler ui = new Handler(Looper.getMainLooper());
    private MediaProjection proyeccion;
    private VirtualDisplay vd;
    private ImageReader lector;
    private HandlerThread hilo;
    private Handler bucle;
    private ExecutorService envios;
    private Envio envio;
    private int ancho, alto, nivel = 1;
    private boolean auto = true;
    // lo que sigue, solo desde «bucle» (salvo lo atómico o volatile)
    private volatile byte[] ultimo;
    private long seq, tUltimo, tNivel, tGiro;
    private volatile long tFallo;
    private Bitmap cruda; // la última imagen, sin girar
    private int crudaAncho, crudaCuartos;
    private int msHacer;
    private final AtomicInteger enviando = new AtomicInteger(), buenos = new AtomicInteger(), malos = new AtomicInteger();
    private volatile long tBueno;
    private volatile int msEnvio;
    private volatile boolean sonando;
    private Uri esteEnlace;

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        if (i == null || "parar".equals(i.getAction())) { parar(""); return START_NOT_STICKY; }
        enPrimerPlano();
        soltar(); // (si ya se estaba compartiendo: se empieza de nuevo con el enlace nuevo)
        try {
            Uri u = esteEnlace = i.getData();
            envio = new Envio(u.getQueryParameter("b"), u.getQueryParameter("s"), u.getQueryParameter("f"), u.getQueryParameter("c"));
            String q = u.getQueryParameter("q");
            auto = true;
            nivel = 1;
            for (int k = 0; k < LADOS.length; k++) if (String.valueOf(LADOS[k]).equals(q)) { nivel = k; auto = false; }
            Intent d = i.getParcelableExtra("datos");
            proyeccion = ((MediaProjectionManager) getSystemService(Context.MEDIA_PROJECTION_SERVICE))
                .getMediaProjection(i.getIntExtra("res", Activity.RESULT_CANCELED), d);
            empezar();
        } catch (Exception e) {
            Log.w(T, "no se pudo empezar", e);
            parar("No se pudo compartir la pantalla: " + e.getMessage());
        }
        return START_NOT_STICKY;
    }

    private void enPrimerPlano() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CANAL, "Compartiendo la pantalla", NotificationManager.IMPORTANCE_LOW));
            b = new Notification.Builder(this, CANAL);
        } else b = new Notification.Builder(this);
        PendingIntent abrir = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent parar = PendingIntent.getService(this, 1, new Intent(this, PantallaService.class).setAction("parar"), PendingIntent.FLAG_IMMUTABLE);
        Notification n = b.setSmallIcon(android.R.drawable.presence_video_online).setContentTitle("Compartiendo la pantalla con cam-ui")
            .setContentIntent(abrir).setOngoing(true)
            .addAction(new Notification.Action.Builder(null, "Detener", parar).build()).build();
        if (Build.VERSION.SDK_INT >= 29) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
        else startForeground(1, n);
    }

    private void empezar() {
        final MediaProjection esta = proyeccion;
        proyeccion.registerCallback(new MediaProjection.Callback() {
            @Override public void onStop() {
                if (proyeccion != esta) return;
                if (apagada()) cortada("Se cortó al apagarse la pantalla del móvil."); // (Android 15 y otros la cortan ellos)
                else parar("Se ha dejado de compartir.");
            }
        }, ui);
        activo = true;
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(2);
        pendiente(this, esteEnlace); // (si algo mata la app a medias, al abrirla se ofrece seguir)
        luz(true);
        estado = "Conectando…";
        aviso = "";
        tBueno = tNivel = SystemClock.elapsedRealtime();
        // los números siguen subiendo aunque se pare y se vuelva a empezar con el mismo enlace (si no,
        // cam-ui tomaría los fotogramas nuevos por atrasados)
        seq = System.currentTimeMillis() / 20;
        tUltimo = 0;
        tSin = SystemClock.elapsedRealtime();
        malos.set(0); buenos.set(0); enviando.set(0);
        msEnvio = msHacer = 0;
        mirarPostura();
        wifiDespierta(true);
        envios = Executors.newFixedThreadPool(A_LA_VEZ);
        hilo = new HandlerThread("pantalla");
        hilo.start();
        bucle = new Handler(hilo.getLooper());
        ajustar();
        final Envio e = envio;
        envios.execute(() -> {
            try { if (!e.esLocal()) ui.post(() -> parar("Ese enlace no es de un cam-ui de tu red.")); else bucle.post(vuelta); }
            catch (Exception x) { ui.post(() -> parar("No se encuentra el PC de cam-ui. ¿Está el móvil en la misma wifi?")); }
        });
        if (Build.VERSION.SDK_INT >= 29 && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
            sonido(esta, e);
    }

    /** La pantalla del móvil, como está ahora (girada o no). */
    @SuppressWarnings("deprecation")
    private Point medida() {
        Point p = new Point();
        Display d = ((DisplayManager) getSystemService(DISPLAY_SERVICE)).getDisplay(Display.DEFAULT_DISPLAY);
        d.getRealSize(p);
        // Hay apps que no giran la pantalla: tumban ellas lo que enseñan (una videollamada). Android sigue
        // en vertical y no avisa a nadie; se sabe por cómo se sujeta el móvil. Al revés, no: un vídeo a
        // pantalla completa con el móvil derecho ya llega bien.
        if (posible != sujeto && SystemClock.elapsedRealtime() - tPosible > 1000) sujeto = posible;
        int q = sujeto < 0 ? 0 : (sujeto - d.getRotation()) & 3;
        cuartos = girar && p.y > p.x && (q & 1) == 1 ? q : 0;
        return p;
    }

    private OrientationEventListener postura;
    private volatile int posible = -1, sujeto = -1, cuartos; // cuartos de vuelta, como Display.getRotation()
    private volatile long tPosible;

    private void mirarPostura() {
        posible = sujeto = -1;
        postura = new OrientationEventListener(this) {
            @Override public void onOrientationChanged(int o) {
                if (o < 0) return; // tumbado en una mesa: como estaba
                int k = ((o + 45) / 90) % 4;
                int lejos = Math.abs(o - k * 90);
                if (Math.min(lejos, 360 - lejos) > 30) return;
                k = (4 - k) % 4;
                if (k != posible) { posible = k; tPosible = SystemClock.elapsedRealtime(); }
            }
        };
        if (postura.canDetectOrientation()) postura.enable();
    }

    /** Tamaño de lo que se manda: el de la pantalla (girada o no), reducido al nivel de calidad. */
    private synchronized void ajustar() {
        if (proyeccion == null) return;
        Point p = medida();
        float k = Math.min(1f, LADOS[nivel] / (float) Math.max(p.x, p.y));
        int w = Math.max(2, Math.round(p.x * k / 2) * 2), h = Math.max(2, Math.round(p.y * k / 2) * 2);
        if (vd != null && w == ancho && h == alto) return;
        ancho = w; alto = h;
        cruda = null;
        ultimo = null; // (la imagen de antes de girar ya no vale)
        tSin = SystemClock.elapsedRealtime();
        ImageReader viejo = lector;
        lector = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 3);
        int dpi = getResources().getDisplayMetrics().densityDpi;
        if (vd == null) vd = proyeccion.createVirtualDisplay("cam-ui", w, h, dpi, DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, lector.getSurface(), null, null);
        else {
            // primero se suelta la superficie vieja, y la nueva se da un momento después: con todo a la vez,
            // Android 14 colocaba la imagen con las medidas de antes de girar (pequeña, en una esquina)
            vd.setSurface(null);
            vd.resize(w, h, dpi);
            final ImageReader nuevo = lector;
            ui.postDelayed(() -> { synchronized (this) { if (vd != null && lector == nuevo) vd.setSurface(nuevo.getSurface()); } }, 150);
        }
        if (viejo != null) viejo.close();
    }

    @Override public void onConfigurationChanged(Configuration c) { super.onConfigurationChanged(c); if (activo) ajustar(); }

    private final Runnable vuelta = new Runnable() {
        public void run() {
            long t = SystemClock.elapsedRealtime();
            try { copiar(t); } catch (Exception e) { Log.w(T, "fotograma", e); }
            if (activo && bucle != null) bucle.postDelayed(this, Math.max(1, 1000 / FPS - (SystemClock.elapsedRealtime() - t)));
        }
    };

    private volatile long tSin; // desde cuándo se espera la primera imagen de esta superficie

    /** Con la pantalla quieta, Android 14 a veces no da ni la primera imagen: se queda esperando a que algo se
     *  mueva. Al quitarle la superficie y volver a dársela, la pinta entera. */
    private void empujar(long t) {
        if (cruda != null || t - tSin < 1200) return;
        tSin = t;
        Log.i(T, "sin imagen todavía: se vuelve a pedir");
        synchronized (this) {
            if (vd == null || lector == null) return;
            vd.setSurface(null);
            final ImageReader este = lector;
            ui.postDelayed(() -> { synchronized (this) { if (vd != null && lector == este) vd.setSurface(este.getSurface()); } }, 100);
        }
    }

    private void copiar(long t) {
        // (diez minutos: si se cierra cam-ui y se vuelve a abrir, sigue solo)
        if (t - tBueno > 600000) { ui.post(() -> cortada("Se perdió la conexión con cam-ui.")); return; }
        // ¿ha girado? No todos los móviles avisan (o no a un servicio): se mira, que no cuesta nada
        if (t - tGiro > 250) { tGiro = t; ajustar(); }
        empujar(t);
        if (enviando.get() >= A_LA_VEZ || t - tFallo < 1000) return;
        byte[] jpg = null;
        long enc = 0, tomada = t;
        int w = 0, h = 0;
        synchronized (this) {
            Image im = lector == null ? null : lector.acquireLatestImage();
            if (im != null) {
                h = im.getHeight();
                long hace = (System.nanoTime() - im.getTimestamp()) / 1000000; // cuándo salió en la pantalla
                if (hace > 0 && hace < 500) tomada = t - hace;
                Image.Plane pl = im.getPlanes()[0];
                Bitmap b = Bitmap.createBitmap(pl.getRowStride() / pl.getPixelStride(), h, Bitmap.Config.ARGB_8888);
                b.copyPixelsFromBuffer(pl.getBuffer());
                crudaAncho = im.getWidth();
                im.close();
                if (cruda != null) cruda.recycle();
                cruda = b;
            }
            // (también si solo ha cambiado cómo se sujeta el móvil: con la pantalla quieta no hay imagen nueva)
            int q = cuartos;
            if (cruda != null && (im != null || q != crudaCuartos)) {
                crudaCuartos = q;
                Bitmap b = cruda;
                if (b.getWidth() != crudaAncho || q != 0) {
                    Matrix m = new Matrix();
                    m.postRotate(-90 * q);
                    b = Bitmap.createBitmap(cruda, 0, 0, crudaAncho, cruda.getHeight(), m, false);
                }
                w = b.getWidth(); h = b.getHeight();
                ByteArrayOutputStream o = new ByteArrayOutputStream(200000);
                b.compress(Bitmap.CompressFormat.JPEG, 80, o);
                if (b != cruda) b.recycle();
                jpg = ultimo = o.toByteArray();
                enc = SystemClock.elapsedRealtime() - t;
                msHacer = (int) (0.8 * msHacer + 0.2 * enc);
            }
        }
        // pantalla quieta: Android no da fotogramas nuevos; se repite el último cada segundo
        if (jpg == null) { jpg = ultimo; if (jpg == null || t - tUltimo < 1000) return; }
        tUltimo = t;
        final byte[] d = jpg;
        final long n = ++seq;
        final String st = "enc=" + enc + ";post=" + msEnvio + ";w=" + w + ";h=" + h + ";n=" + A_LA_VEZ + ";scr=1;app=1";
        final Envio e = envio;
        final long toma = tomada;
        enviando.incrementAndGet();
        envios.execute(() -> {
            long t1 = SystemClock.elapsedRealtime();
            try {
                int c = e.fotograma(d, n, st, toma, SystemClock.elapsedRealtime());
                if (c == 200) {
                    tBueno = SystemClock.elapsedRealtime();
                    msEnvio = (int) (0.8 * msEnvio + 0.2 * (tBueno - t1));
                    buenos.incrementAndGet(); malos.set(0);
                    estado = sonando ? "✅ Llega la imagen y el sonido." : "✅ Llega la imagen (sin sonido).";
                } else if (c != 404) { tFallo = SystemClock.elapsedRealtime(); estado = "⚠️ cam-ui se está cerrando o abriendo…";
                } else if (malos.incrementAndGet() <= 20) tFallo = SystemClock.elapsedRealtime(); // uno por segundo: puede estar volviendo a abrirse
                else ui.post(() -> cortada("cam-ui ha cerrado esta conexión."));
            } catch (Exception x) { tFallo = SystemClock.elapsedRealtime(); estado = "⚠️ Sin conexión con cam-ui ahora mismo…"; Log.i(T, "envio: " + x); }
            finally { enviando.decrementAndGet(); }
        });
        // la wifi (o el móvil, haciendo las imágenes) no da para unos 15 por segundo: un escalón menos
        if (auto && nivel < LADOS.length - 1 && t - tNivel > 3000 && (msEnvio > A_LA_VEZ * 67 || msHacer > 60)) {
            Log.i(T, "más pequeña: envío " + msEnvio + " ms, hacerla " + msHacer + " ms");
            nivel++; tNivel = t; msEnvio = msHacer = 0; ajustar();
        } else if (auto && nivel > 1 && t - tNivel > 30000 && msEnvio > 0 && msEnvio < 60 && msHacer < 25) {
            nivel--; tNivel = t; msEnvio = msHacer = 0; ajustar(); // va sobrado: se prueba otra vez más grande
        }
    }

    @TargetApi(29)
    private void sonido(final MediaProjection p, final Envio e) {
        final AudioRecord r;
        try {
            r = new AudioRecord.Builder()
                .setAudioPlaybackCaptureConfig(new AudioPlaybackCaptureConfiguration.Builder(p)
                    .addMatchingUsage(AudioAttributes.USAGE_MEDIA).addMatchingUsage(AudioAttributes.USAGE_GAME)
                    .addMatchingUsage(AudioAttributes.USAGE_UNKNOWN).build())
                .setAudioFormat(new AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(HZ)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                .setBufferSizeInBytes(HZ * 2).build();
            r.startRecording();
        } catch (Exception x) { Log.w(T, "sonido", x); return; }
        final ExecutorService uno = Executors.newSingleThreadExecutor();
        final AtomicInteger cola = new AtomicInteger();
        new Thread(() -> {
            long n = System.currentTimeMillis() * (HZ / 1000);
            while (activo && proyeccion == p) {
                byte[] b = new byte[HZ * 2 * 15 / 100];
                int g = 0;
                while (g < b.length && activo) { int k = r.read(b, g, b.length - g); if (k <= 0) break; g += k; }
                if (g < b.length) break;
                final long primera = n;
                n += b.length / 2;
                if (cola.get() > 12) continue; // cam-ui no contesta: se pierde (las muestras van numeradas)
                cola.incrementAndGet();
                uno.execute(() -> {
                    try { sonando = e.sonido(b, HZ, primera) == 200; } catch (Exception x) { Log.i(T, "sonido: " + x); }
                    finally { cola.decrementAndGet(); }
                });
            }
            sonando = false;
            try { r.stop(); } catch (Exception x) { }
            r.release();
            uno.shutdownNow();
        }, "sonido").start();
    }

    private android.net.wifi.WifiManager.WifiLock[] wifi;

    /** Para ahorrar, Android duerme la wifi entre envío y envío, y cada imagen espera a que despierte: 100 ms o
     *  más, aunque pese poco (visto en un registro real: 15 KB, 150 ms). Mientras se comparte, despierta. */
    @SuppressWarnings("deprecation")
    private void wifiDespierta(boolean si) {
        try {
            if (wifi == null && si) {
                android.net.wifi.WifiManager w = (android.net.wifi.WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
                // (según el Android vale uno u otro; el que no, no hace nada)
                wifi = Build.VERSION.SDK_INT >= 29
                    ? new android.net.wifi.WifiManager.WifiLock[] { w.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "cam-ui rapido"),
                        w.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF, "cam-ui") }
                    : new android.net.wifi.WifiManager.WifiLock[] { w.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF, "cam-ui") };
                for (android.net.wifi.WifiManager.WifiLock l : wifi) { l.setReferenceCounted(false); l.acquire(); }
            } else if (wifi != null && !si) {
                for (android.net.wifi.WifiManager.WifiLock l : wifi) if (l.isHeld()) l.release();
                wifi = null;
            }
        } catch (Exception e) { Log.w(T, "wifi despierta", e); }
    }

    private PowerManager.WakeLock[] luz;

    /** Con la pantalla apagada no hay nada que compartir, y muchos Android cortan. Mientras se comparte no se
     *  apaga sola por ahorro (sí baja el brillo); y si se apaga con el botón, la app no se duerme. */
    @SuppressWarnings("deprecation")
    private void luz(boolean si) {
        try {
            if (luz == null && si) {
                PowerManager m = (PowerManager) getSystemService(POWER_SERVICE);
                luz = new PowerManager.WakeLock[] { m.newWakeLock(PowerManager.SCREEN_DIM_WAKE_LOCK, "camui:pantalla"),
                    m.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "camui:compartir") };
                for (PowerManager.WakeLock l : luz) { l.setReferenceCounted(false); l.acquire(); }
            } else if (luz != null && !si) {
                for (PowerManager.WakeLock l : luz) if (l.isHeld()) l.release();
                luz = null;
            }
        } catch (Exception e) { Log.w(T, "luz", e); }
    }

    private boolean apagada() {
        return !((PowerManager) getSystemService(POWER_SERVICE)).isInteractive()
            || ((KeyguardManager) getSystemService(KEYGUARD_SERVICE)).isKeyguardLocked();
    }

    // ---- lo que se estaba compartiendo cuando se cortó sin querer: se ofrece seguir --

    /** El enlace de lo que quedó a medias, o null. */
    static Uri pendiente(Context c) {
        String u = c.getSharedPreferences("ajustes", MODE_PRIVATE).getString("pendiente", "");
        return u.isEmpty() ? null : Uri.parse(u);
    }

    static void pendiente(Context c, Uri u) {
        c.getSharedPreferences("ajustes", MODE_PRIVATE).edit().putString("pendiente", u == null ? "" : u.toString()).apply();
    }

    /** Se ha cortado sin que nadie lo pidiera. Android no deja volver solo (hay que decirle que sí otra vez):
     *  queda un aviso, y un botón en la app. */
    private void cortada(String por) {
        final Uri u = esteEnlace;
        parar(por);
        pendiente(this, u);
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel("cortada", "Volver a compartir", NotificationManager.IMPORTANCE_HIGH));
            b = new Notification.Builder(this, "cortada");
        } else b = new Notification.Builder(this).setPriority(Notification.PRIORITY_HIGH);
        PendingIntent abrir = PendingIntent.getActivity(this, 2, new Intent(this, MainActivity.class).setAction("seguir")
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE);
        nm.notify(2, b.setSmallIcon(android.R.drawable.presence_video_online).setContentTitle("Toca para seguir compartiendo la pantalla")
            .setContentText(por).setContentIntent(abrir).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PUBLIC).build());
    }

    private synchronized void soltar() {
        activo = false;
        wifiDespierta(false);
        luz(false);
        if (postura != null) { postura.disable(); postura = null; }
        MediaProjection p = proyeccion;
        proyeccion = null;
        if (hilo != null) { hilo.quit(); hilo = null; }
        if (envios != null) { envios.shutdownNow(); envios = null; }
        if (vd != null) { vd.release(); vd = null; }
        if (lector != null) { lector.close(); lector = null; }
        if (p != null) p.stop();
        cruda = null;
        ultimo = null;
    }

    private void parar(String por) {
        soltar();
        pendiente(this, null);
        aviso = por;
        Actualizar.alSalir(this);
        stopForeground(true);
        stopSelf();
    }

    @Override public void onDestroy() { soltar(); super.onDestroy(); }
}
