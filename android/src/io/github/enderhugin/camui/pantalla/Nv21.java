// Nv21.java
package io.github.enderhugin.camui.pantalla;

/** La imagen de la cámara (tres planos, con huecos) en un solo bloque NV21, girada de paso. Sin nada de
 *  Android, para poder probarlo en un PC (tests/unit_nv21.py). */
public final class Nv21 {
    private Nv21() { }

    /** y, u, v: los planos; fy, fuv: bytes por fila; pu: bytes entre un valor de color y el siguiente; w, h:
     *  tamaño (pares); giro: grados a la derecha (0, 90, 180, 270). Deja en «o» la imagen de w×h, o de h×w. */
    public static void girar(byte[] y, byte[] u, byte[] v, int fy, int fuv, int pu, int w, int h, int giro, byte[] o) {
        int k = 0;
        switch (giro) {
            case 90: for (int c = 0; c < w; c++) for (int p = (h - 1) * fy + c; p >= 0; p -= fy) o[k++] = y[p]; break;
            case 180: for (int f = h - 1; f >= 0; f--) for (int p = f * fy + w - 1, a = f * fy; p >= a; p--) o[k++] = y[p]; break;
            case 270: for (int c = w - 1; c >= 0; c--) for (int p = c, a = (h - 1) * fy + c; p <= a; p += fy) o[k++] = y[p]; break;
            default: for (int f = 0; f < h; f++, k += w) System.arraycopy(y, f * fy, o, k, w);
        }
        final int cw = w / 2, ch = h / 2;
        switch (giro) {
            case 90: for (int c = 0; c < cw; c++) for (int f = ch - 1; f >= 0; f--) { int p = f * fuv + c * pu; o[k++] = v[p]; o[k++] = u[p]; } break;
            case 180: for (int f = ch - 1; f >= 0; f--) for (int c = cw - 1; c >= 0; c--) { int p = f * fuv + c * pu; o[k++] = v[p]; o[k++] = u[p]; } break;
            case 270: for (int c = cw - 1; c >= 0; c--) for (int f = 0; f < ch; f++) { int p = f * fuv + c * pu; o[k++] = v[p]; o[k++] = u[p]; } break;
            default: for (int f = 0; f < ch; f++) for (int c = 0; c < cw; c++) { int p = f * fuv + c * pu; o[k++] = v[p]; o[k++] = u[p]; }
        }
    }

    /** Cuánto hay que girar lo que da la cámara para que salga derecho. sensor: cómo está montada (grados);
     *  sujeto: cómo se sujeta el móvil (0 derecho, 90 tumbado sobre su lado derecho…, como lo da Android). */
    public static int giro(int sensor, int sujeto, boolean frontal) {
        return (sensor + (frontal ? 360 - sujeto : sujeto)) % 360;
    }
}
