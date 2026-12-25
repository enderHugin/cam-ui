// CamaraService.java
package io.github.enderhugin.camui.pantalla;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.YuvImage;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.Image;
import android.media.ImageReader;
import android.media.MediaRecorder;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.util.Range;
import android.util.Size;
import android.view.OrientationEventListener;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.Collections;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** La cámara del móvil (y su micrófono) para cam-ui. Va por su cuenta: a la vez que la pantalla o sin ella, al
 *  cambiar de app y con el móvil apagado. Si otra app necesita la cámara se le deja, y al soltarla sigue. */
public class CamaraService extends Service {
    static volatile boolean activo = false;
    static volatile String estado = "", aviso = "";
    static volatile byte[] ultima;       // lo último que se ha mandado (para verlo en la app)
    static volatile Uri enlace;

    private static final String T = "camui-camara", CANAL = "camara";
    private static final int A_LA_VEZ = 3, HZ = 48000;
    private static final int[][] TAM = { { 1920, 1080 }, { 1280, 720 }, { 960, 540 }, { 640, 360 } };

    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile Envio envio;
    private HandlerThread hilo;
    private Handler bucle;
    private ExecutorService envios;
    // lo que sigue, solo desde «bucle» (salvo lo atómico o volatile)
    private CameraDevice camara;
    private ImageReader lector;
    private int nivel, sensor, vez;
    private boolean frontal, relojReal;
    private byte[] py, pu, pv;
    private long seq, tNivel, tImagen;
    private final AtomicInteger enviando = new AtomicInteger(), malos = new AtomicInteger();
    private volatile long tBueno, tFallo, tPosible;
    private volatile int msEnvio, msHacer, posible, sujeto;
    private volatile boolean sonando, micro;
    private OrientationEventListener postura;
    private PowerManager.WakeLock despierto;
    private WifiManager.WifiLock[] wifi;

    static boolean frontal(Context c) { return c.getSharedPreferences("ajustes", MODE_PRIVATE).getBoolean("frontal", false); }
    static boolean micro(Context c) { return c.getSharedPreferences("ajustes", MODE_PRIVATE).getBoolean("micro", true); }

    /** Lo que se estaba compartiendo si algo cerró la app a medias, o null. */
    static Uri pendiente(Context c) {
        String u = c.getSharedPreferences("ajustes", MODE_PRIVATE).getString("camara", "");
        return u.isEmpty() ? null : Uri.parse(u);
    }

    private void guardar(Uri u) {
        getSharedPreferences("ajustes", MODE_PRIVATE).edit().putString("camara", u == null ? "" : u.toString()).apply();
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        String que = i == null ? "parar" : i.getAction();
        if ("parar".equals(que)) { parar(""); return START_NOT_STICKY; }
        if ("cambiar".equals(que)) { if (activo) bucle.post(this::abrir); return START_NOT_STICKY; } // (otra cámara: ver frontal)
        micro = micro(this) && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        try {
            enPrimerPlano();
            soltar();
            Uri u = enlace = i.getData();
            envio = new Envio(u.getQueryParameter("b"), u.getQueryParameter("s"), u.getQueryParameter("f"), u.getQueryParameter("c"));
            empezar();
        } catch (Exception e) {
            Log.w(T, "no se pudo empezar", e);
            parar("No se pudo compartir la cámara: " + e.getMessage());
        }
        return START_NOT_STICKY;
    }

    private void enPrimerPlano() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CANAL, "Compartiendo la cámara", NotificationManager.IMPORTANCE_LOW));
            b = new Notification.Builder(this, CANAL);
        } else b = new Notification.Builder(this);
        PendingIntent abrir = PendingIntent.getActivity(this, 3, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent parar = PendingIntent.getService(this, 4, new Intent(this, CamaraService.class).setAction("parar"), PendingIntent.FLAG_IMMUTABLE);
        Notification n = b.setSmallIcon(android.R.drawable.presence_video_online).setContentTitle("Compartiendo la cámara con cam-ui")
            .setContentIntent(abrir).setOngoing(true)
            .addAction(new Notification.Action.Builder(null, "Detener", parar).build()).build();
        if (Build.VERSION.SDK_INT >= 30) startForeground(3, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA
            | (micro ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0));
        else startForeground(3, n);
    }

    private void empezar() {
        activo = true;
        guardar(enlace);
        estado = "Abriendo la cámara…";
        aviso = "";
        nivel = 1;
        tBueno = tNivel = SystemClock.elapsedRealtime();
        seq = System.currentTimeMillis() / 20; // (sigue subiendo aunque se pare y se vuelva a empezar)
        enviando.set(0); malos.set(0);
        msEnvio = msHacer = 0;
        despierto(true);
        posible = sujeto = 0;
        postura = new OrientationEventListener(this) {
            @Override public void onOrientationChanged(int o) {
                if (o < 0) return; // tumbado en una mesa: como estaba
                int k = ((o + 45) / 90) % 4, lejos = Math.abs(o - k * 90);
                if (Math.min(lejos, 360 - lejos) > 30) return;
                if (k * 90 != posible) { posible = k * 90; tPosible = SystemClock.elapsedRealtime(); }
            }
        };
        if (postura.canDetectOrientation()) postura.enable();
        envios = Executors.newFixedThreadPool(A_LA_VEZ);
        hilo = new HandlerThread("camara");
        hilo.start();
        bucle = new Handler(hilo.getLooper());
        final Envio e = envio;
        envios.execute(() -> {
            try { if (!e.esLocal()) { ui.post(() -> parar("Ese enlace no es de un cam-ui de tu red.")); return; } }
            catch (Exception x) { ui.post(() -> parar("No se encuentra el PC de cam-ui. ¿Está el móvil en la misma wifi?")); return; }
            Handler h = bucle;
            if (h != null) { h.post(this::abrir); h.postDelayed(vigila, 1000); }
        });
        if (micro) sonido(e);
    }

    // ---- la cámara --

    private void cerrarCamara() {
        vez++;
        if (camara != null) { try { camara.close(); } catch (Exception e) { } camara = null; }
        if (lector != null) { lector.close(); lector = null; }
    }

    @SuppressWarnings("deprecation")
    private void abrir() {
        cerrarCamara();
        if (!activo) return;
        final int esta = vez;
        tImagen = SystemClock.elapsedRealtime();
        try {
            final CameraManager m = (CameraManager) getSystemService(CAMERA_SERVICE);
            frontal = frontal(this);
            String id = null;
            for (String c : m.getCameraIdList()) {
                Integer f = m.getCameraCharacteristics(c).get(CameraCharacteristics.LENS_FACING);
                if (f != null && f == (frontal ? CameraCharacteristics.LENS_FACING_FRONT : CameraCharacteristics.LENS_FACING_BACK)) { id = c; break; }
            }
            if (id == null) { // (una tableta con una sola cámara)
                id = m.getCameraIdList()[0];
                Integer f = m.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
                frontal = f != null && f == CameraCharacteristics.LENS_FACING_FRONT;
            }
            final CameraCharacteristics c = m.getCameraCharacteristics(id);
            Integer s = c.get(CameraCharacteristics.SENSOR_ORIENTATION), r = c.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE);
            sensor = s == null ? 90 : s;
            relojReal = r != null && r == CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME;
            Size z = tam(c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP).getOutputSizes(ImageFormat.YUV_420_888));
            Log.i(T, "cámara " + id + " a " + z + ", sensor a " + sensor);
            lector = ImageReader.newInstance(z.getWidth(), z.getHeight(), ImageFormat.YUV_420_888, 3);
            lector.setOnImageAvailableListener(this::imagen, bucle);
            final ImageReader este = lector;
            m.openCamera(id, new CameraDevice.StateCallback() {
                @Override public void onOpened(final CameraDevice d) {
                    if (esta != vez || !activo) { d.close(); return; }
                    camara = d;
                    try {
                        d.createCaptureSession(Collections.singletonList(este.getSurface()), new CameraCaptureSession.StateCallback() {
                            @Override public void onConfigured(CameraCaptureSession ses) {
                                if (esta != vez) return;
                                try {
                                    CaptureRequest.Builder q = d.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
                                    q.addTarget(este.getSurface());
                                    q.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO);
                                    Range<Integer> f = ritmo(c.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES));
                                    if (f != null) q.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, f);
                                    ses.setRepeatingRequest(q.build(), null, bucle);
                                } catch (Exception e) { otra(esta, "no arranca: " + e); }
                            }
                            @Override public void onConfigureFailed(CameraCaptureSession ses) { otra(esta, "no se configura"); }
                        }, bucle);
                    } catch (Exception e) { otra(esta, "sesión: " + e); }
                }
                @Override public void onDisconnected(CameraDevice d) { d.close(); otra(esta, "se la ha quedado otra app"); }
                @Override public void onError(CameraDevice d, int e) { d.close(); otra(esta, "error " + e); }
            }, bucle);
        } catch (Exception e) { otra(esta, "abrir: " + e); }
    }

    /** La cámara no está (la usa otra app, o ha fallado): se vuelve a intentar cada dos segundos. */
    private void otra(int cual, String por) {
        if (cual != vez || !activo) return;
        Log.i(T, "sin cámara: " + por);
        cerrarCamara();
        estado = "⏸ La cámara la está usando otra app. En cuanto la suelte, sigue sola.";
        final int esta = vez;
        final Handler h = bucle;
        if (h != null) h.postDelayed(() -> { if (esta == vez) abrir(); }, 2000);
    }

    /** El tamaño de esta calidad, o el más parecido que tenga la cámara. */
    private Size tam(Size[] hay) {
        Size m = hay[0];
        long mejor = Long.MAX_VALUE;
        for (Size s : hay) {
            if ((s.getWidth() | s.getHeight()) % 2 != 0) continue;
            long d = Math.abs((long) s.getWidth() * s.getHeight() - (long) TAM[nivel][0] * TAM[nivel][1])
                + (Math.abs(s.getWidth() * 9 - s.getHeight() * 16) > s.getHeight() ? 200000 : 0); // (mejor apaisada, 16:9)
            if (d < mejor) { mejor = d; m = s; }
        }
        return m;
    }

    /** 30 por segundo, que pueda bajar a 15 con poca luz. */
    private static Range<Integer> ritmo(Range<Integer>[] hay) {
        Range<Integer> m = null;
        int mejor = Integer.MAX_VALUE;
        if (hay != null) for (Range<Integer> r : hay) {
            int d = Math.abs(r.getUpper() - 30) * 10 + Math.abs(r.getLower() - 15);
            if (d < mejor) { mejor = d; m = r; }
        }
        return m;
    }

    private static byte[] plano(Image.Plane p, byte[] a) {
        ByteBuffer b = p.getBuffer();
        int n = b.remaining();
        if (a == null || a.length < n) a = new byte[n];
        b.get(a, 0, n);
        return a;
    }

    private void imagen(ImageReader de) {
        if (de != lector) return;
        Image im = null;
        try {
            im = de.acquireLatestImage();
            if (im == null) return;
            long t = SystemClock.elapsedRealtime();
            tImagen = t;
            if (enviando.get() >= A_LA_VEZ || t - tFallo < 1000) return;
            long hace = ((relojReal ? SystemClock.elapsedRealtimeNanos() : System.nanoTime()) - im.getTimestamp()) / 1000000;
            final long tomada = hace >= 0 && hace < 1000 ? t - hace : t;
            if (posible != sujeto && t - tPosible > 600) sujeto = posible;
            final int w = im.getWidth(), h = im.getHeight(), g = Nv21.giro(sensor, sujeto, frontal);
            Image.Plane[] p = im.getPlanes();
            py = plano(p[0], py); pu = plano(p[1], pu); pv = plano(p[2], pv);
            final byte[] n21 = new byte[w * h * 3 / 2];
            Nv21.girar(py, pu, pv, p[0].getRowStride(), p[1].getRowStride(), p[1].getPixelStride(), w, h, g, n21);
            im.close();
            im = null;
            final int gw = g % 180 == 0 ? w : h, gh = g % 180 == 0 ? h : w;
            final long n = ++seq;
            final Envio e = envio;
            enviando.incrementAndGet();
            envios.execute(() -> mandar(e, n21, gw, gh, n, t, tomada));
        } catch (Exception x) { Log.w(T, "imagen", x); }
        finally { if (im != null) im.close(); }
    }

    private void mandar(Envio e, byte[] n21, int w, int h, long n, long t, long tomada) {
        try {
            ByteArrayOutputStream o = new ByteArrayOutputStream(200000);
            new YuvImage(n21, ImageFormat.NV21, w, h, null).compressToJpeg(new Rect(0, 0, w, h), 80, o);
            byte[] d = ultima = o.toByteArray();
            long t1 = SystemClock.elapsedRealtime();
            msHacer = (int) (0.8 * msHacer + 0.2 * (t1 - t));
            int c = e.fotograma(d, n, "enc=" + (t1 - t) + ";post=" + msEnvio + ";w=" + w + ";h=" + h + ";n=" + A_LA_VEZ + ";scr=0;app=1", tomada, t1);
            if (c == 200) {
                tBueno = SystemClock.elapsedRealtime();
                msEnvio = (int) (0.8 * msEnvio + 0.2 * (tBueno - t1));
                malos.set(0);
                estado = sonando ? "✅ Llega la imagen y el sonido." : "✅ Llega la imagen (sin sonido).";
            } else if (c != 404) { tFallo = SystemClock.elapsedRealtime(); estado = "⚠️ cam-ui se está cerrando o abriendo…";
            } else if (malos.incrementAndGet() <= 20) tFallo = SystemClock.elapsedRealtime();
            else ui.post(() -> parar("cam-ui ha cerrado esta conexión. Vuelve a tocar «Compartir la cámara»."));
        } catch (Exception x) { tFallo = SystemClock.elapsedRealtime(); estado = "⚠️ Sin conexión con cam-ui ahora mismo…"; Log.i(T, "envio: " + x); }
        finally { enviando.decrementAndGet(); }
    }

    /** Una vez por segundo: la calidad, según dé la wifi; y si la cámara se queda callada, otra vez. */
    private final Runnable vigila = new Runnable() {
        public void run() {
            if (!activo) return;
            long t = SystemClock.elapsedRealtime();
            if (t - tBueno > 600000) { ui.post(() -> parar("Se perdió la conexión con cam-ui.")); return; }
            if (camara != null && t - tImagen > 5000) abrir();
            else if (camara != null && nivel < TAM.length - 1 && t - tNivel > 4000 && (msEnvio > A_LA_VEZ * 60 || msHacer > A_LA_VEZ * 50)) {
                Log.i(T, "más pequeña: envío " + msEnvio + " ms, hacerla " + msHacer + " ms");
                nivel++; tNivel = t; msEnvio = msHacer = 0; abrir();
            } else if (camara != null && nivel > 1 && t - tNivel > 60000 && msEnvio > 0 && msEnvio < 50 && msHacer < 40) {
                nivel--; tNivel = t; msEnvio = msHacer = 0; abrir();
            }
            Handler h = bucle;
            if (h != null) h.postDelayed(this, 1000);
        }
    };

    // ---- el micrófono --

    private void sonido(final Envio e) {
        final AudioRecord r;
        try {
            int min = AudioRecord.getMinBufferSize(HZ, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            r = new AudioRecord(MediaRecorder.AudioSource.CAMCORDER, HZ, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, HZ * 2));
            r.startRecording();
        } catch (Exception x) { Log.w(T, "sonido", x); return; }
        final ExecutorService uno = Executors.newSingleThreadExecutor();
        final AtomicInteger cola = new AtomicInteger();
        new Thread(() -> {
            long n = System.currentTimeMillis() * (HZ / 1000);
            while (activo && envio == e) {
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
        }, "micro").start();
    }

    // ---- que ni el móvil ni la wifi se duerman, y acabar --

    @SuppressWarnings("deprecation")
    private void despierto(boolean si) {
        try {
            if (si && despierto == null) {
                despierto = ((PowerManager) getSystemService(POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "camui:camara");
                despierto.setReferenceCounted(false);
                despierto.acquire();
                WifiManager w = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
                wifi = Build.VERSION.SDK_INT >= 29
                    ? new WifiManager.WifiLock[] { w.createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "cam-ui camara rapida"),
                        w.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "cam-ui camara") }
                    : new WifiManager.WifiLock[] { w.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "cam-ui camara") };
                for (WifiManager.WifiLock l : wifi) { l.setReferenceCounted(false); l.acquire(); }
            } else if (!si) {
                if (despierto != null && despierto.isHeld()) despierto.release();
                despierto = null;
                if (wifi != null) for (WifiManager.WifiLock l : wifi) if (l.isHeld()) l.release();
                wifi = null;
            }
        } catch (Exception e) { Log.w(T, "despierto", e); }
    }

    private void soltar() {
        activo = false;
        envio = null;
        despierto(false);
        if (postura != null) { postura.disable(); postura = null; }
        final HandlerThread t = hilo;
        if (t != null) { // (hasta que la cámara no esté suelta de verdad, no se puede volver a abrir)
            bucle.post(() -> { cerrarCamara(); t.quit(); });
            try { t.join(2000); } catch (InterruptedException e) { }
            hilo = null; bucle = null;
        }
        if (envios != null) { envios.shutdown(); envios = null; }
        ultima = null;
    }

    private void parar(String por) {
        soltar();
        aviso = por;
        guardar(null);
        Actualizar.alSalir(this);
        stopForeground(true);
        stopSelf();
    }

    @Override public void onDestroy() { soltar(); super.onDestroy(); }
}
