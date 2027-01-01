// camara.cpp
// La cámara virtual de cam-ui para Windows (pack 86): un filtro de DirectShow, que es por donde buscan cámaras Zoom, Teams,
// Chrome, Edge, OBS, Skype... en todos los Windows, desde el 7. No es un driver: es una DLL que abre el programa que usa la
// cámara. Coge la imagen que cam-ui deja en memoria compartida, la pone al tamaño y formato que ese programa pide y se la
// da. Si cam-ui no está enviando, sale un cartel que lo dice.
//   g++ (mingw-w64), en 64 y en 32 bits: ver construir.sh. Escrita de cero para cam-ui; licencia MIT.
//
// Registrarla: regsvr32 /s /n /i:user cam-ui-camara64.dll   solo para este usuario, sin permiso de administrador
//              regsvr32 /s cam-ui-camara64.dll              para todos (administrador)          (quitarla: con /u)
//
// Memoria compartida (la escribe camui.py, clase CamuiCam):
//   "cam-ui-camara" (4096 bytes): Cabecera. Dice cómo se llama la de la imagen, que cambia con cada tamaño.
//   "cam-ui-camara-<pid>-<vez>": tres huecos de «hueco» bytes, NV12 sin relleno. El fotograma n está en el hueco n % 3.
#define NO_DSHOW_STRSAFE
#include <windows.h>
#include <mmsystem.h>
#include <dshow.h>
#include <dvdmedia.h>
#include <ks.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <new>
#include "sin_imagen.h"

// {504e1109-4355-4ba7-a9e6-a6ae39784789}
static const GUID CLSID_CAMARA = {0x504e1109, 0x4355, 0x4ba7, {0xa9, 0xe6, 0xa6, 0xae, 0x39, 0x78, 0x47, 0x89}};
static const wchar_t NOMBRE[] = L"cam-ui";
static const DWORD MAGIA = 0x31495543; // "CUI1"

// formatos: los que de verdad entienden los programas de videollamadas (Chrome, por ejemplo, no entiende NV12)
static const GUID SUB_I420 = {0x30323449, 0, 0x10, {0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71}};
static const GUID SUB_NV12 = {0x3231564e, 0, 0x10, {0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71}};
enum { F_I420, F_YUY2, F_NV12, F_RGB24, N_FORM };
static const int BITS[N_FORM] = {12, 16, 12, 24};
static const DWORD CUATRO[N_FORM] = {0x30323449, 0x32595559, 0x3231564e, BI_RGB};
static const GUID *const SUBS[N_FORM] = {&SUB_I420, &MEDIASUBTYPE_YUY2, &SUB_NV12, &MEDIASUBTYPE_RGB24};
static const REFERENCE_TIME A30 = 333333, A60 = 166666, A5 = 2000000;

// (sin esto, arrastra media biblioteca de C++: 190 KB en vez de 50)
void *operator new(size_t n) { return malloc(n); }
void *operator new[](size_t n) { return malloc(n); }
void *operator new(size_t n, const std::nothrow_t &) noexcept { return malloc(n); }
void *operator new[](size_t n, const std::nothrow_t &) noexcept { return malloc(n); }
void operator delete(void *p) noexcept { free(p); }
void operator delete[](void *p) noexcept { free(p); }
void operator delete(void *p, size_t) noexcept { free(p); }
void operator delete[](void *p, size_t) noexcept { free(p); }

template <class T> static inline T mn(T a, T b) { return a < b ? a : b; }
template <class T> static inline T mx(T a, T b) { return a > b ? a : b; }

static HINSTANCE g_dll;
static volatile LONG g_vivos;

struct Cabecera {
    DWORD magia, ancho, alto, fps100;     // (fps * 100)
    volatile DWORD n;                     // cuántos fotogramas lleva (0: todavía ninguno)
    volatile DWORD estado;                // 1: enviando; 0: ha terminado
    DWORD hueco, pid;
    volatile unsigned long long latido;   // GetTickCount64 del último
    wchar_t datos[64];
};

// ---- lo que envía cam-ui --

class Lector {
    HANDLE hc, hd;
    const Cabecera *c;
    const BYTE *d;
    DWORD dh;                             // el hueco con el que se abrió d: nunca se lee más allá de 3 * dh
    wchar_t cual[64];
    unsigned long long mirado;            // cuándo se buscó por última vez, si no estaba
    void soltar_datos() { if (d) UnmapViewOfFile(d); if (hd) CloseHandle(hd); d = 0; hd = 0; dh = 0; cual[0] = 0; }
public:
    Lector() : hc(0), hd(0), c(0), d(0), dh(0), mirado(0) { cual[0] = 0; }
    ~Lector() { soltar(); }
    void soltar() { soltar_datos(); if (c) UnmapViewOfFile(c); if (hc) CloseHandle(hc); c = 0; hc = 0; }

    /** ¿Está cam-ui enviando? De paso, su tamaño y sus fps. Si ha terminado (o se ha cerrado de golpe), lo suelta todo,
     *  para que pueda volver a empezar con otro tamaño. */
    bool hay(int *w, int *h, int *fps100) {
        if (!c) {
            if (GetTickCount64() - mirado < 150) return false;
            mirado = GetTickCount64();
            hc = OpenFileMappingW(FILE_MAP_READ, FALSE, L"cam-ui-camara");
            if (!hc) return false;
            c = (const Cabecera *)MapViewOfFile(hc, FILE_MAP_READ, 0, 0, sizeof(Cabecera));
            if (!c) { soltar(); return false; }
        }
        if (c->magia != MAGIA || c->estado != 1 || !c->n || GetTickCount64() - c->latido > 3000
            || c->ancho < 16 || c->alto < 16 || c->ancho > 8192 || c->alto > 8192 || (c->ancho | c->alto) & 1
            || c->hueco < c->ancho * c->alto * 3 / 2) { soltar(); return false; }
        if (w) { *w = c->ancho; *h = c->alto; }
        if (fps100) *fps100 = c->fps100;
        return true;
    }
    DWORD cuantos() const { return c ? c->n : 0; }

    /** La última imagen (NV12), o NULL. */
    const BYTE *ultima(int *w, int *h) {
        if (!hay(w, h, 0)) return 0;
        wchar_t q[64];
        memcpy(q, c->datos, sizeof q);
        q[63] = 0;
        if (!d || wcscmp(q, cual)) {
            soltar_datos();
            hd = OpenFileMappingW(FILE_MAP_READ, FALSE, q);
            if (!hd) return 0;
            dh = c->hueco;
            d = (const BYTE *)MapViewOfFile(hd, FILE_MAP_READ, 0, 0, (SIZE_T)dh * 3);
            if (!d) { soltar_datos(); return 0; }
            memcpy(cual, q, sizeof q);
        }
        // (si cam-ui cambia de tamaño justo ahora, lo leído arriba puede ser mitad de antes y mitad de después: a lo sumo
        // sale una imagen rara, pero no se lee fuera, que tumbaría el programa de videollamadas)
        if ((unsigned long long)*w * *h * 3 / 2 > dh) { soltar_datos(); return 0; }
        return d + (SIZE_T)dh * (c->n % 3);
    }
};

// ---- ponerla al tamaño y formato que piden --

class Lienzo {                            // la imagen ya a su tamaño: Y, U y V aparte
    BYTE *m;
    int *tx;
    int w, h, tw, tdw;
public:
    BYTE *y, *u, *v;
    Lienzo() : m(0), tx(0), w(0), h(0), tw(0), tdw(0), y(0), u(0), v(0) { }
    ~Lienzo() { delete[] m; delete[] tx; }
    bool medida(int aw, int ah) {
        if (m && aw == w && ah == h) return true;
        delete[] m; delete[] tx;
        m = new (std::nothrow) BYTE[aw * ah * 3 / 2];
        tx = new (std::nothrow) int[aw + 2];
        if (!m || !tx) return false;
        w = aw; h = ah; y = m; u = m + w * h; v = u + w * h / 4; tw = tdw = 0;
        return true;
    }
    void negro() { memset(y, 16, w * h); memset(u, 128, w * h / 2); }

    /** Un plano de sw×sh (cada punto, a «paso» bytes) a dw×dh en d, con interpolación. */
    void plano(const BYTE *s, int sw, int sh, int linea, int paso, BYTE *d, int dlinea, int dw, int dh) {
        if (sw == dw && sh == dh) {
            for (int j = 0; j < dh; j++) {
                const BYTE *a = s + (SIZE_T)j * linea;
                BYTE *b = d + j * dlinea;
                if (paso == 1) memcpy(b, a, dw); else for (int i = 0; i < dw; i++) b[i] = a[i * paso];
            }
            return;
        }
        for (int i = 0; i < dw; i++) {    // dónde cae cada columna (en 1/256)
            int p = (int)(((long long)(2 * i + 1) * sw * 128) / dw) - 128;
            tx[i] = p < 0 ? 0 : p > (sw - 1) * 256 ? (sw - 1) * 256 : p;
        }
        for (int j = 0; j < dh; j++) {
            int p = (int)(((long long)(2 * j + 1) * sh * 128) / dh) - 128;
            p = p < 0 ? 0 : p > (sh - 1) * 256 ? (sh - 1) * 256 : p;
            const BYTE *a = s + (SIZE_T)(p >> 8) * linea, *b = (p >> 8) < sh - 1 ? a + linea : a;
            int fy = p & 255;
            BYTE *o = d + j * dlinea;
            for (int i = 0; i < dw; i++) {
                int x = (tx[i] >> 8) * paso, fx = tx[i] & 255, x1 = (tx[i] >> 8) < sw - 1 ? x + paso : x;
                int t = a[x] * (256 - fx) + a[x1] * fx, k = b[x] * (256 - fx) + b[x1] * fx;
                o[i] = (BYTE)((t * (256 - fy) + k * fy + 32768) >> 16);
            }
        }
    }

    /** La imagen de cam-ui, entera y sin estirar: si no tiene la misma forma, con bandas negras. */
    void imagen(const BYTE *s, int sw, int sh) {
        int dw = w, dh = h;
        if ((long long)sw * h > (long long)sh * w) dh = (int)((long long)sh * w / sw) & ~1; else dw = (int)((long long)sw * h / sh) & ~1;
        if (dw < 2) dw = 2;
        if (dh < 2) dh = 2;
        int x = ((w - dw) / 2) & ~1, yy = ((h - dh) / 2) & ~1;
        if (dw != w || dh != h) negro();
        plano(s, sw, sh, sw, 1, y + yy * w + x, w, dw, dh);
        const BYTE *c = s + (SIZE_T)sw * sh;
        int o = yy / 2 * (w / 2) + x / 2;
        plano(c, sw / 2, sh / 2, sw, 2, u + o, w / 2, dw / 2, dh / 2);
        plano(c + 1, sw / 2, sh / 2, sw, 2, v + o, w / 2, dw / 2, dh / 2);
    }

    /** El cartel: «cam-ui no está enviando». */
    void cartel() {
        memset(y, 28, w * h);
        memset(u, 128, w * h / 2);
        int dw = w * 3 / 4, dh = dw * CARTEL_H / CARTEL_W;
        if (dh > h * 3 / 4) { dh = h * 3 / 4; dw = dh * CARTEL_W / CARTEL_H; }
        int x0 = (w - dw) / 2, y0 = (h - dh) / 2;
        for (int j = 0; j < dh; j++) for (int i = 0; i < dw; i++) {
            int px = i * CARTEL_W / dw, py = j * CARTEL_H / dh, k = py * CARTEL_W + px;
            y[(y0 + j) * w + x0 + i] = (BYTE)(28 + ((CARTEL[k >> 2] >> ((k & 3) * 2)) & 3) * 62);
        }
    }

    static BYTE tope(int v) { return v < 0 ? 0 : v > 255 ? 255 : (BYTE)v; }

    /** A lo que se ha pedido. linea: puntos por línea de ese búfer (puede ser más ancho que la imagen). */
    void sacar(int f, BYTE *d, int linea, bool del_reves) const {
        if (f == F_RGB24) {
            int paso = (linea * 3 + 3) & ~3;
            for (int j = 0; j < h; j++) {
                BYTE *o = d + (SIZE_T)paso * (del_reves ? h - 1 - j : j);
                const BYTE *a = y + j * w, *b = u + j / 2 * (w / 2), *c = v + j / 2 * (w / 2);
                for (int i = 0; i < w; i++, o += 3) {
                    int l = 298 * (a[i] - 16) + 128, cu = b[i / 2] - 128, cv = c[i / 2] - 128;
                    o[0] = tope((l + 516 * cu) >> 8);
                    o[1] = tope((l - 100 * cu - 208 * cv) >> 8);
                    o[2] = tope((l + 409 * cv) >> 8);
                }
            }
        } else if (f == F_YUY2) {
            for (int j = 0; j < h; j++) {
                BYTE *o = d + (SIZE_T)linea * 2 * j;
                const BYTE *a = y + j * w, *b = u + j / 2 * (w / 2), *c = v + j / 2 * (w / 2);
                for (int i = 0; i < w / 2; i++, o += 4) { o[0] = a[2 * i]; o[1] = b[i]; o[2] = a[2 * i + 1]; o[3] = c[i]; }
            }
        } else {
            for (int j = 0; j < h; j++) memcpy(d + (SIZE_T)linea * j, y + j * w, w);
            BYTE *o = d + (SIZE_T)linea * h;
            if (f == F_NV12) for (int j = 0; j < h / 2; j++) for (int i = 0; i < w / 2; i++) {
                o[(SIZE_T)linea * j + 2 * i] = u[j * (w / 2) + i];
                o[(SIZE_T)linea * j + 2 * i + 1] = v[j * (w / 2) + i];
            } else for (int j = 0; j < h / 2; j++) {
                memcpy(o + (SIZE_T)(linea / 2) * j, u + j * (w / 2), w / 2);
                memcpy(o + (SIZE_T)(linea / 2) * (h / 2 + j), v + j * (w / 2), w / 2);
            }
        }
    }
};

// ---- tipos --

static void vaciar(AM_MEDIA_TYPE *t) {
    if (t->cbFormat) CoTaskMemFree(t->pbFormat);
    if (t->pUnk) t->pUnk->Release();
    t->cbFormat = 0; t->pbFormat = 0; t->pUnk = 0;
}
static void borrar(AM_MEDIA_TYPE *t) { if (t) { vaciar(t); CoTaskMemFree(t); } }
static HRESULT copiar(AM_MEDIA_TYPE *d, const AM_MEDIA_TYPE *s) {
    *d = *s;
    if (d->pUnk) d->pUnk->AddRef();
    if (s->cbFormat) {
        d->pbFormat = (BYTE *)CoTaskMemAlloc(s->cbFormat);
        if (!d->pbFormat) { d->cbFormat = 0; return E_OUTOFMEMORY; }
        memcpy(d->pbFormat, s->pbFormat, s->cbFormat);
    }
    return S_OK;
}

struct Formato { int f, w, h; REFERENCE_TIME cada; };

static DWORD bytes_de(int f, int w, int h) { return f == F_RGB24 ? ((w * 3 + 3) & ~3) * h : (DWORD)w * h * BITS[f] / 8; }

static HRESULT hacer(AM_MEDIA_TYPE *t, const Formato &q) {
    memset(t, 0, sizeof *t);
    VIDEOINFOHEADER *v = (VIDEOINFOHEADER *)CoTaskMemAlloc(sizeof(VIDEOINFOHEADER));
    if (!v) return E_OUTOFMEMORY;
    memset(v, 0, sizeof *v);
    v->bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    v->bmiHeader.biWidth = q.w;
    v->bmiHeader.biHeight = q.h;
    v->bmiHeader.biPlanes = 1;
    v->bmiHeader.biBitCount = (WORD)BITS[q.f];
    v->bmiHeader.biCompression = CUATRO[q.f];
    v->bmiHeader.biSizeImage = bytes_de(q.f, q.w, q.h);
    v->AvgTimePerFrame = q.cada;
    v->dwBitRate = (DWORD)mn<unsigned long long>(0xffffffffull, 80000000ull * v->bmiHeader.biSizeImage / (unsigned long long)q.cada);
    v->rcSource.right = v->rcTarget.right = q.w;
    v->rcSource.bottom = v->rcTarget.bottom = q.h;
    t->majortype = MEDIATYPE_Video;
    t->subtype = *SUBS[q.f];
    t->bFixedSizeSamples = TRUE;
    t->lSampleSize = v->bmiHeader.biSizeImage;
    t->formattype = FORMAT_VideoInfo;
    t->cbFormat = sizeof(VIDEOINFOHEADER);
    t->pbFormat = (BYTE *)v;
    return S_OK;
}

/** ¿Sabemos dar eso? */
static bool leer(const AM_MEDIA_TYPE *t, Formato *q) {
    if (!t || t->majortype != MEDIATYPE_Video || t->formattype != FORMAT_VideoInfo || t->cbFormat < sizeof(VIDEOINFOHEADER) || !t->pbFormat) return false;
    const VIDEOINFOHEADER *v = (const VIDEOINFOHEADER *)t->pbFormat;
    for (q->f = 0; q->f < N_FORM; q->f++) if (t->subtype == *SUBS[q->f]) break;
    q->w = v->bmiHeader.biWidth;
    q->h = v->bmiHeader.biHeight < 0 ? -v->bmiHeader.biHeight : v->bmiHeader.biHeight;
    q->cada = v->AvgTimePerFrame > 0 ? v->AvgTimePerFrame : A30;
    if (q->cada < A60) q->cada = A60;
    if (q->cada > 10 * A5) q->cada = 10 * A5;
    return q->f < N_FORM && q->w >= 16 && q->h >= 16 && q->w <= 8192 && q->h <= 8192 && !((q->w | q->h) & 1);
}

class Filtro;

// ---- la salida: lo que ve el programa como «la cámara» --

class Salida : public IPin, public IAMStreamConfig, public IKsPropertySet, public IQualityControl {
    Filtro *const fi;
    IPin *otro;
    IMemInputPin *entrada;
    IMemAllocator *alm;
    AM_MEDIA_TYPE tipo;                   // el acordado (o el pedido con SetFormat)
    bool fijado;
    Formato sale;
    HANDLE hilo, alto;
    volatile LONG pausa;
    int medidas[10][2], nmed;

    bool acordar(IPin *p, const AM_MEDIA_TYPE *t, HRESULT *r);
    HRESULT almacen();
    void trabajar();
    static DWORD WINAPI arranca(void *yo) { ((Salida *)yo)->trabajar(); return 0; }
public:
    explicit Salida(Filtro *f);
    virtual ~Salida();
    int cuantos() const { return nmed * N_FORM; }
    HRESULT el(int k, AM_MEDIA_TYPE *t) const {
        if (k < 0 || k >= cuantos()) return VFW_S_NO_MORE_ITEMS;
        Formato q = {k % N_FORM, medidas[k / N_FORM][0], medidas[k / N_FORM][1], A30};
        return hacer(t, q);
    }
    HRESULT preparar() { return otro && alm ? alm->Commit() : S_OK; }
    void correr();
    void pausar() { pausa = 1; }          // (sin esperar al hilo: quien pinta puede tenerlo retenido hasta que se pare)
    void parar();

    STDMETHODIMP QueryInterface(REFIID i, void **p);
    STDMETHODIMP_(ULONG) AddRef();
    STDMETHODIMP_(ULONG) Release();
    // IPin
    STDMETHODIMP Connect(IPin *p, const AM_MEDIA_TYPE *t);
    STDMETHODIMP ReceiveConnection(IPin *, const AM_MEDIA_TYPE *) { return E_UNEXPECTED; }
    STDMETHODIMP Disconnect();
    STDMETHODIMP ConnectedTo(IPin **p) { if (!p) return E_POINTER; *p = otro; if (!otro) return VFW_E_NOT_CONNECTED; otro->AddRef(); return S_OK; }
    STDMETHODIMP ConnectionMediaType(AM_MEDIA_TYPE *t) { if (!t) return E_POINTER; if (!otro) { memset(t, 0, sizeof *t); return VFW_E_NOT_CONNECTED; } return copiar(t, &tipo); }
    STDMETHODIMP QueryPinInfo(PIN_INFO *i);
    STDMETHODIMP QueryDirection(PIN_DIRECTION *d) { if (!d) return E_POINTER; *d = PINDIR_OUTPUT; return S_OK; }
    STDMETHODIMP QueryId(LPWSTR *s) { if (!s) return E_POINTER; *s = (LPWSTR)CoTaskMemAlloc(4); if (!*s) return E_OUTOFMEMORY; (*s)[0] = L'1'; (*s)[1] = 0; return S_OK; }
    STDMETHODIMP QueryAccept(const AM_MEDIA_TYPE *t) { Formato q; return leer(t, &q) ? S_OK : S_FALSE; }
    STDMETHODIMP EnumMediaTypes(IEnumMediaTypes **e);
    STDMETHODIMP QueryInternalConnections(IPin **, ULONG *) { return E_NOTIMPL; }
    STDMETHODIMP EndOfStream() { return E_UNEXPECTED; }
    STDMETHODIMP BeginFlush() { return E_UNEXPECTED; }
    STDMETHODIMP EndFlush() { return E_UNEXPECTED; }
    STDMETHODIMP NewSegment(REFERENCE_TIME, REFERENCE_TIME, double) { return E_UNEXPECTED; }
    // IAMStreamConfig
    STDMETHODIMP SetFormat(AM_MEDIA_TYPE *t);
    STDMETHODIMP GetFormat(AM_MEDIA_TYPE **t);
    STDMETHODIMP GetNumberOfCapabilities(int *n, int *tam) { if (!n || !tam) return E_POINTER; *n = cuantos(); *tam = sizeof(VIDEO_STREAM_CONFIG_CAPS); return S_OK; }
    STDMETHODIMP GetStreamCaps(int k, AM_MEDIA_TYPE **t, BYTE *c);
    // IKsPropertySet: «es un pin de captura»
    STDMETHODIMP Set(REFGUID, DWORD, LPVOID, DWORD, LPVOID, DWORD) { return E_NOTIMPL; }
    STDMETHODIMP Get(REFGUID s, DWORD id, LPVOID, DWORD, LPVOID d, DWORD n, DWORD *r) {
        if (s != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED;
        if (id != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED;
        if (r) *r = sizeof(GUID);
        if (!d) return r ? S_OK : E_POINTER;
        if (n < sizeof(GUID)) return E_UNEXPECTED;
        *(GUID *)d = PIN_CATEGORY_CAPTURE;
        return S_OK;
    }
    STDMETHODIMP QuerySupported(REFGUID s, DWORD id, DWORD *t) {
        if (s != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED;
        if (id != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED;
        if (t) *t = 1;                    // (KSPROPERTY_SUPPORT_GET)
        return S_OK;
    }
    // IQualityControl (es una cámara: no se le puede pedir que vaya más despacio)
    STDMETHODIMP Notify(IBaseFilter *, Quality) { return S_OK; }
    STDMETHODIMP SetSink(IQualityControl *) { return S_OK; }
};

class Filtro : public IBaseFilter, public IAMFilterMiscFlags, public IPersistPropertyBag {
    volatile LONG refs;
    FILTER_STATE st;
    IFilterGraph *grafo;
    wchar_t nombre[128];
public:
    CRITICAL_SECTION cs;
    IReferenceClock *reloj;
    REFERENCE_TIME cero;
    Salida *pin;

    Filtro() : refs(1), st(State_Stopped), grafo(0), reloj(0), cero(0) {
        InterlockedIncrement(&g_vivos);
        InitializeCriticalSection(&cs);
        wcscpy(nombre, NOMBRE);
        pin = new Salida(this);
    }
    virtual ~Filtro() {
        pin->parar();
        delete pin;
        if (reloj) reloj->Release();
        DeleteCriticalSection(&cs);
        InterlockedDecrement(&g_vivos);
    }
    FILTER_STATE estado() const { return st; }

    STDMETHODIMP QueryInterface(REFIID i, void **p) {
        if (!p) return E_POINTER;
        if (i == IID_IUnknown || i == IID_IPersist || i == IID_IMediaFilter || i == IID_IBaseFilter) *p = (IBaseFilter *)this;
        else if (i == IID_IAMFilterMiscFlags) *p = (IAMFilterMiscFlags *)this;
        else if (i == IID_IPersistPropertyBag) *p = (IPersistPropertyBag *)this;
        else { *p = 0; return E_NOINTERFACE; }
        AddRef();
        return S_OK;
    }
    STDMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&refs); }
    STDMETHODIMP_(ULONG) Release() { LONG r = InterlockedDecrement(&refs); if (!r) delete this; return r; }
    STDMETHODIMP GetClassID(CLSID *c) { if (!c) return E_POINTER; *c = CLSID_CAMARA; return S_OK; }

    STDMETHODIMP Stop() { EnterCriticalSection(&cs); pin->parar(); st = State_Stopped; LeaveCriticalSection(&cs); return S_OK; }
    STDMETHODIMP Pause() {
        EnterCriticalSection(&cs);
        HRESULT r = S_OK;
        if (st == State_Stopped) r = pin->preparar(); else if (st == State_Running) pin->pausar();
        if (SUCCEEDED(r)) { st = State_Paused; r = S_OK; }
        LeaveCriticalSection(&cs);
        return r;
    }
    STDMETHODIMP Run(REFERENCE_TIME t) {
        EnterCriticalSection(&cs);
        HRESULT r = S_OK;
        if (st == State_Stopped) r = pin->preparar();
        if (SUCCEEDED(r)) { cero = t; if (st != State_Running) pin->correr(); st = State_Running; r = S_OK; }
        LeaveCriticalSection(&cs);
        return r;
    }
    STDMETHODIMP GetState(DWORD, FILTER_STATE *s) { if (!s) return E_POINTER; *s = st; return st == State_Paused ? VFW_S_CANT_CUE : S_OK; }
    STDMETHODIMP SetSyncSource(IReferenceClock *c) {
        EnterCriticalSection(&cs);
        if (c) c->AddRef();
        if (reloj) reloj->Release();
        reloj = c;
        LeaveCriticalSection(&cs);
        return S_OK;
    }
    STDMETHODIMP GetSyncSource(IReferenceClock **c) { if (!c) return E_POINTER; EnterCriticalSection(&cs); *c = reloj; if (reloj) reloj->AddRef(); LeaveCriticalSection(&cs); return S_OK; }

    STDMETHODIMP EnumPins(IEnumPins **e);
    STDMETHODIMP FindPin(LPCWSTR id, IPin **p) {
        if (!p) return E_POINTER;
        *p = 0;
        if (!id || wcscmp(id, L"1")) return VFW_E_NOT_FOUND;
        *p = pin; pin->AddRef();
        return S_OK;
    }
    STDMETHODIMP QueryFilterInfo(FILTER_INFO *i) {
        if (!i) return E_POINTER;
        wcscpy(i->achName, nombre);
        i->pGraph = grafo;
        if (grafo) grafo->AddRef();
        return S_OK;
    }
    STDMETHODIMP JoinFilterGraph(IFilterGraph *g, LPCWSTR n) { // (sin AddRef: así lo manda DirectShow)
        grafo = g;
        if (n) { wcsncpy(nombre, n, 127); nombre[127] = 0; }
        return S_OK;
    }
    STDMETHODIMP QueryVendorInfo(LPWSTR *) { return E_NOTIMPL; }
    STDMETHODIMP_(ULONG) GetMiscFlags() { return AM_FILTER_MISC_FLAGS_IS_SOURCE; }
    STDMETHODIMP InitNew() { return S_OK; }
    STDMETHODIMP Load(IPropertyBag *, IErrorLog *) { return S_OK; }
    STDMETHODIMP Save(IPropertyBag *, BOOL, BOOL) { return E_NOTIMPL; }
};

// ---- las dos listas que pide DirectShow --

class ListaPines : public IEnumPins {
    volatile LONG refs; Filtro *f; int k;
public:
    ListaPines(Filtro *a, int n) : refs(1), f(a), k(n) { f->AddRef(); }
    virtual ~ListaPines() { f->Release(); }
    STDMETHODIMP QueryInterface(REFIID i, void **p) { if (!p) return E_POINTER; if (i != IID_IUnknown && i != IID_IEnumPins) { *p = 0; return E_NOINTERFACE; } *p = this; AddRef(); return S_OK; }
    STDMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&refs); }
    STDMETHODIMP_(ULONG) Release() { LONG r = InterlockedDecrement(&refs); if (!r) delete this; return r; }
    STDMETHODIMP Next(ULONG n, IPin **p, ULONG *d) {
        if (!p || (n != 1 && !d)) return E_POINTER;
        ULONG h = 0;
        if (n && k == 0) { *p = f->pin; (*p)->AddRef(); k = 1; h = 1; }
        if (d) *d = h;
        return h == n ? S_OK : S_FALSE;
    }
    STDMETHODIMP Skip(ULONG n) { k += n; if (k > 1) { k = 1; return S_FALSE; } return S_OK; }
    STDMETHODIMP Reset() { k = 0; return S_OK; }
    STDMETHODIMP Clone(IEnumPins **e) { if (!e) return E_POINTER; *e = new (std::nothrow) ListaPines(f, k); return *e ? S_OK : E_OUTOFMEMORY; }
};

class ListaTipos : public IEnumMediaTypes {
    volatile LONG refs; Filtro *f; int k;
public:
    ListaTipos(Filtro *a, int n) : refs(1), f(a), k(n) { f->AddRef(); }
    virtual ~ListaTipos() { f->Release(); }
    STDMETHODIMP QueryInterface(REFIID i, void **p) { if (!p) return E_POINTER; if (i != IID_IUnknown && i != IID_IEnumMediaTypes) { *p = 0; return E_NOINTERFACE; } *p = this; AddRef(); return S_OK; }
    STDMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&refs); }
    STDMETHODIMP_(ULONG) Release() { LONG r = InterlockedDecrement(&refs); if (!r) delete this; return r; }
    STDMETHODIMP Next(ULONG n, AM_MEDIA_TYPE **t, ULONG *d) {
        if (!t || (n != 1 && !d)) return E_POINTER;
        ULONG h = 0;
        for (; h < n && k < f->pin->cuantos(); h++, k++) {
            t[h] = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
            if (!t[h]) break;
            if (FAILED(f->pin->el(k, t[h]))) { CoTaskMemFree(t[h]); break; }
        }
        if (d) *d = h;
        return h == n ? S_OK : S_FALSE;
    }
    STDMETHODIMP Skip(ULONG n) { k += n; if (k > f->pin->cuantos()) { k = f->pin->cuantos(); return S_FALSE; } return S_OK; }
    STDMETHODIMP Reset() { k = 0; return S_OK; }
    STDMETHODIMP Clone(IEnumMediaTypes **e) { if (!e) return E_POINTER; *e = new (std::nothrow) ListaTipos(f, k); return *e ? S_OK : E_OUTOFMEMORY; }
};

STDMETHODIMP Filtro::EnumPins(IEnumPins **e) { if (!e) return E_POINTER; *e = new (std::nothrow) ListaPines(this, 0); return *e ? S_OK : E_OUTOFMEMORY; }

// ---- Salida --

Salida::Salida(Filtro *f) : fi(f), otro(0), entrada(0), alm(0), fijado(false), hilo(0), alto(0), pausa(0), nmed(0) {
    static const int ESTAS[][2] = {{1280, 720}, {1920, 1080}, {960, 540}, {848, 480}, {640, 360}, {640, 480}, {320, 240}};
    Lector l;
    int w, h;
    if (l.hay(&w, &h, 0)) { medidas[0][0] = w; medidas[0][1] = h; nmed = 1; } // primero, el tamaño de verdad
    for (unsigned k = 0; k < sizeof ESTAS / sizeof ESTAS[0]; k++) {
        bool ya = nmed && medidas[0][0] == ESTAS[k][0] && medidas[0][1] == ESTAS[k][1];
        if (!ya) { medidas[nmed][0] = ESTAS[k][0]; medidas[nmed++][1] = ESTAS[k][1]; }
    }
    alto = CreateEventW(0, TRUE, FALSE, 0);
    el(0, &tipo);
    leer(&tipo, &sale);
}

Salida::~Salida() {
    if (alm) alm->Release();
    if (entrada) entrada->Release();
    if (otro) otro->Release();
    vaciar(&tipo);
    CloseHandle(alto);
}

STDMETHODIMP Salida::QueryInterface(REFIID i, void **p) {
    if (!p) return E_POINTER;
    if (i == IID_IUnknown || i == IID_IPin) *p = (IPin *)this;
    else if (i == IID_IAMStreamConfig) *p = (IAMStreamConfig *)this;
    else if (i == IID_IKsPropertySet) *p = (IKsPropertySet *)this;
    else if (i == IID_IQualityControl) *p = (IQualityControl *)this;
    else { *p = 0; return E_NOINTERFACE; }
    AddRef();
    return S_OK;
}
STDMETHODIMP_(ULONG) Salida::AddRef() { return fi->AddRef(); } // (vive lo que vive el filtro)
STDMETHODIMP_(ULONG) Salida::Release() { return fi->Release(); }

STDMETHODIMP Salida::QueryPinInfo(PIN_INFO *i) {
    if (!i) return E_POINTER;
    i->pFilter = fi; fi->AddRef();
    i->dir = PINDIR_OUTPUT;
    wcscpy(i->achName, L"Video");
    return S_OK;
}

STDMETHODIMP Salida::EnumMediaTypes(IEnumMediaTypes **e) { if (!e) return E_POINTER; *e = new (std::nothrow) ListaTipos(fi, 0); return *e ? S_OK : E_OUTOFMEMORY; }

/** ¿Le vale t al otro? Si sí, queda conectado. */
bool Salida::acordar(IPin *p, const AM_MEDIA_TYPE *t, HRESULT *r) {
    Formato q;
    if (!leer(t, &q)) return false;
    AM_MEDIA_TYPE mio;
    if (FAILED(copiar(&mio, t))) return false;
    vaciar(&tipo);
    tipo = mio;
    sale = q;
    otro = p; p->AddRef();
    *r = p->ReceiveConnection((IPin *)this, &tipo);
    if (SUCCEEDED(*r)) {
        *r = p->QueryInterface(IID_IMemInputPin, (void **)&entrada);
        if (SUCCEEDED(*r)) *r = almacen();
        if (SUCCEEDED(*r)) return true;
        p->Disconnect();
        if (alm) { alm->Release(); alm = 0; }
        if (entrada) { entrada->Release(); entrada = 0; }
    }
    otro->Release();
    otro = 0;
    return false;
}

/** De quién son los búferes: los del otro, si los tiene; si no, los de Windows. */
HRESULT Salida::almacen() {
    ALLOCATOR_PROPERTIES pide, hay;
    memset(&pide, 0, sizeof pide);
    entrada->GetAllocatorRequirements(&pide);
    if (pide.cBuffers < 3) pide.cBuffers = 3;
    LONG n = (LONG)tipo.lSampleSize, m = (LONG)bytes_de(sale.f, sale.w, sale.h);
    pide.cbBuffer = mx(pide.cbBuffer, mx(n, m));
    if (pide.cbAlign < 1) pide.cbAlign = 1;
    for (int k = 0; k < 2; k++) {
        IMemAllocator *a = 0;
        HRESULT r = k == 0 ? entrada->GetAllocator(&a)
            : CoCreateInstance(CLSID_MemoryAllocator, 0, CLSCTX_INPROC_SERVER, IID_IMemAllocator, (void **)&a);
        if (FAILED(r) || !a) continue;
        if (SUCCEEDED(a->SetProperties(&pide, &hay)) && hay.cbBuffer >= m && hay.cBuffers >= 1
            && SUCCEEDED(entrada->NotifyAllocator(a, FALSE))) { alm = a; return S_OK; }
        a->Release();
    }
    return VFW_E_NO_ALLOCATOR;
}

STDMETHODIMP Salida::Connect(IPin *p, const AM_MEDIA_TYPE *t) {
    if (!p) return E_POINTER;
    EnterCriticalSection(&fi->cs);
    HRESULT r = VFW_E_NO_ACCEPTABLE_TYPES, x = S_OK;
    bool si = false;
    PIN_DIRECTION d;
    if (otro) r = VFW_E_ALREADY_CONNECTED;
    else if (fi->estado() != State_Stopped) r = VFW_E_NOT_STOPPED;
    else if (FAILED(p->QueryDirection(&d)) || d != PINDIR_INPUT) r = VFW_E_INVALID_DIRECTION;
    else if (t && t->formattype != GUID_NULL && t->majortype != GUID_NULL && t->subtype != GUID_NULL) si = acordar(p, t, &x); // justo ese
    else {
        // el pedido con SetFormat, y si no se pidió nada, los nuestros por orden y luego los suyos
        AM_MEDIA_TYPE e;
        memset(&e, 0, sizeof e);
        if (SUCCEEDED(copiar(&e, &tipo))) { if (!t || t->subtype == GUID_NULL || t->subtype == e.subtype) si = acordar(p, &e, &x); vaciar(&e); }
        for (int k = 0; !si && !fijado && k < cuantos(); k++) {
            if (FAILED(el(k, &e))) break;
            if (!t || t->subtype == GUID_NULL || t->subtype == e.subtype) si = acordar(p, &e, &x);
            vaciar(&e);
        }
        IEnumMediaTypes *l = 0;
        if (!si && !fijado && SUCCEEDED(p->EnumMediaTypes(&l)) && l) {
            AM_MEDIA_TYPE *s = 0;
            while (!si && l->Next(1, &s, 0) == S_OK) { si = acordar(p, s, &x); borrar(s); }
            l->Release();
        }
    }
    LeaveCriticalSection(&fi->cs);
    return si ? S_OK : r;
}

STDMETHODIMP Salida::Disconnect() {
    EnterCriticalSection(&fi->cs);
    HRESULT r = S_FALSE;
    if (fi->estado() != State_Stopped) r = VFW_E_NOT_STOPPED;
    else if (otro) {
        if (alm) { alm->Decommit(); alm->Release(); alm = 0; }
        if (entrada) { entrada->Release(); entrada = 0; }
        otro->Release();
        otro = 0;
        r = S_OK;
    }
    LeaveCriticalSection(&fi->cs);
    return r;
}

STDMETHODIMP Salida::SetFormat(AM_MEDIA_TYPE *t) {
    EnterCriticalSection(&fi->cs);
    HRESULT r = S_OK;
    Formato q;
    AM_MEDIA_TYPE n;
    if (fi->estado() != State_Stopped) r = VFW_E_NOT_STOPPED;
    else if (!t) { fijado = false; if (!otro && SUCCEEDED(r = el(0, &n))) { vaciar(&tipo); tipo = n; leer(&tipo, &sale); } }
    else if (!leer(t, &q)) r = VFW_E_INVALIDMEDIATYPE;
    else if (otro && otro->QueryAccept(t) != S_OK) r = VFW_E_INVALIDMEDIATYPE;
    else if (SUCCEEDED(r = copiar(&n, t))) {
        IPin *p = otro;
        vaciar(&tipo);
        tipo = n;
        sale = q;
        fijado = true;
        if (p) {                          // ya conectado: se vuelve a conectar con el nuevo
            p->AddRef();
            FILTER_INFO i;
            fi->QueryFilterInfo(&i);
            if (i.pGraph) { i.pGraph->Reconnect((IPin *)this); i.pGraph->Release(); }
            p->Release();
        }
    }
    LeaveCriticalSection(&fi->cs);
    return r;
}

STDMETHODIMP Salida::GetFormat(AM_MEDIA_TYPE **t) {
    if (!t) return E_POINTER;
    *t = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
    return *t ? copiar(*t, &tipo) : E_OUTOFMEMORY;
}

STDMETHODIMP Salida::GetStreamCaps(int k, AM_MEDIA_TYPE **t, BYTE *c) {
    if (!t || !c) return E_POINTER;
    if (k < 0) return E_INVALIDARG;
    if (k >= cuantos()) return S_FALSE;
    *t = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
    if (!*t) return E_OUTOFMEMORY;
    HRESULT r = el(k, *t);
    if (FAILED(r)) { CoTaskMemFree(*t); *t = 0; return r; }
    int w = medidas[k / N_FORM][0], h = medidas[k / N_FORM][1];
    VIDEO_STREAM_CONFIG_CAPS *v = (VIDEO_STREAM_CONFIG_CAPS *)c;
    memset(v, 0, sizeof *v);
    v->guid = FORMAT_VideoInfo;
    v->VideoStandard = AnalogVideo_None;
    v->InputSize.cx = v->MinCroppingSize.cx = v->MaxCroppingSize.cx = v->MinOutputSize.cx = v->MaxOutputSize.cx = w;
    v->InputSize.cy = v->MinCroppingSize.cy = v->MaxCroppingSize.cy = v->MinOutputSize.cy = v->MaxOutputSize.cy = h;
    v->CropGranularityX = v->CropGranularityY = v->CropAlignX = v->CropAlignY = v->OutputGranularityX = v->OutputGranularityY = 2;
    v->MinFrameInterval = A60;
    v->MaxFrameInterval = A5;
    v->MinBitsPerSecond = (LONG)mn(2147483647.0, 8.0 * bytes_de(k % N_FORM, w, h) * 5);
    v->MaxBitsPerSecond = (LONG)mn(2147483647.0, 8.0 * bytes_de(k % N_FORM, w, h) * 60);
    return S_OK;
}

void Salida::correr() {
    pausa = 0;
    if (hilo || !otro || !entrada || !alm) return;
    ResetEvent(alto);
    hilo = CreateThread(0, 0, arranca, this, 0, 0);
    if (hilo) SetThreadPriority(hilo, THREAD_PRIORITY_ABOVE_NORMAL);
}

void Salida::parar() {
    SetEvent(alto);
    if (alm) alm->Decommit();             // (suelta al hilo si espera un búfer)
    if (hilo) { WaitForSingleObject(hilo, INFINITE); CloseHandle(hilo); hilo = 0; }
}

static long long micros() {
    LARGE_INTEGER f, t;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return (long long)((double)t.QuadPart * 1e6 / (double)f.QuadPart);
}

/** El hilo que va dando imágenes: cada una en cuanto cam-ui la deja, sin pasar de los fps pedidos; y si no hay nueva, la
 *  de antes (o el cartel), para que el programa no crea que la cámara se ha colgado. */
void Salida::trabajar() {
    Lector l;
    Lienzo z;
    if (!z.medida(sale.w, sale.h)) return;
    long long cada = sale.cada / 10, ultimo = micros() - 10 * cada, arranque = micros();
    DWORD visto = 0;
    int que = -1;                         // lo que hay en el lienzo: -1 nada, 0 el cartel, 1 una imagen
    bool salto = true;
    int linea = sale.w;
    timeBeginPeriod(1);                   // (si no, «esperar 1 ms» son 15)
    while (WaitForSingleObject(alto, 1) == WAIT_TIMEOUT) {
        if (pausa) continue;
        long long t = micros();
        bool hay = l.hay(0, 0, 0), nueva = hay && l.cuantos() != visto;
        // «ultimo» avanza de «cada» en «cada», así que de media nunca se pasa de los fps pedidos
        if (t - ultimo < (nueva ? cada * 7 / 10 : cada * (hay ? 3 : 2) / 2)) continue;
        if (nueva) {
            int w, h;
            visto = l.cuantos();
            const BYTE *s = l.ultima(&w, &h);
            if (s) { z.imagen(s, w, h); que = 1; }
        }
        if (!hay && que != 0) { z.cartel(); que = 0; visto = 0; }
        if (que < 0) { z.cartel(); que = 0; }
        ultimo = t - ultimo > 2 * cada ? t : ultimo + cada;
        IMediaSample *m = 0;
        HRESULT r = alm->GetBuffer(&m, 0, 0, 0);
        if (FAILED(r) || !m) { if (WaitForSingleObject(alto, 20) != WAIT_TIMEOUT) break; continue; }
        AM_MEDIA_TYPE *cambia = 0;
        if (m->GetMediaType(&cambia) == S_OK && cambia) {  // el que pinta quiere las líneas más anchas
            Formato q;
            if (leer(cambia, &q) && q.f == sale.f && q.w >= sale.w && q.h == sale.h) linea = q.w;
            borrar(cambia);
        }
        BYTE *p = 0;
        LONG n = (LONG)bytes_de(sale.f, linea, sale.h);
        if (SUCCEEDED(m->GetPointer(&p)) && p && m->GetSize() >= n) {
            z.sacar(sale.f, p, linea, ((VIDEOINFOHEADER *)tipo.pbFormat)->bmiHeader.biHeight > 0);
            m->SetActualDataLength(n);
            REFERENCE_TIME a = (micros() - arranque) * 10, b;
            if (fi->reloj && SUCCEEDED(fi->reloj->GetTime(&a))) a -= fi->cero;
            if (a < 0) a = 0;
            b = a + sale.cada;
            m->SetTime(&a, &b);
            m->SetMediaTime(0, 0);
            m->SetSyncPoint(TRUE);
            m->SetPreroll(FALSE);
            m->SetDiscontinuity(salto);
            salto = false;
            r = entrada->Receive(m);
        }
        m->Release();
        if (r != S_OK && WaitForSingleObject(alto, 20) != WAIT_TIMEOUT) break;
    }
    timeEndPeriod(1);
}

// ---- lo que pide Windows a una DLL de estas --

class Fabrica : public IClassFactory {
public:
    STDMETHODIMP QueryInterface(REFIID i, void **p) { if (!p) return E_POINTER; if (i != IID_IUnknown && i != IID_IClassFactory) { *p = 0; return E_NOINTERFACE; } *p = this; return S_OK; }
    STDMETHODIMP_(ULONG) AddRef() { return 2; }
    STDMETHODIMP_(ULONG) Release() { return 1; }
    STDMETHODIMP CreateInstance(IUnknown *o, REFIID i, void **p) {
        if (!p) return E_POINTER;
        *p = 0;
        if (o) return CLASS_E_NOAGGREGATION;
        Filtro *f = new (std::nothrow) Filtro;
        if (!f) return E_OUTOFMEMORY;
        HRESULT r = f->QueryInterface(i, p);
        f->Release();
        return r;
    }
    STDMETHODIMP LockServer(BOOL s) { if (s) InterlockedIncrement(&g_vivos); else InterlockedDecrement(&g_vivos); return S_OK; }
};
static Fabrica g_fabrica;

#define CLAVE L"{504E1109-4355-4BA7-A9E6-A6AE39784789}"

/** Si cam-ui ya no está instalado (camui.py deja apuntado dónde vive), la cámara se quita sola de la lista. */
static bool huerfana() {
    wchar_t p[MAX_PATH];
    DWORD n = sizeof p;
    if (RegGetValueW(HKEY_CURRENT_USER, L"Software\\Classes\\CLSID\\" CLAVE, L"Programa", RRF_RT_REG_SZ, 0, p, &n) || !p[0]) return false;
    if (GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES) return false;
    DWORD e = GetLastError();
    if (e != ERROR_FILE_NOT_FOUND && e != ERROR_PATH_NOT_FOUND) return false;
    static const REGSAM VISTAS[] = {KEY_WOW64_64KEY, KEY_WOW64_32KEY};
    static const wchar_t *const DE[] = {L"Software\\Classes\\CLSID", L"Software\\Classes\\CLSID\\{860BB310-5D01-11D0-BD3B-00A0C911CE86}\\Instance"};
    for (int v = 0; v < 2; v++) for (int k = 0; k < 2; k++) {
        HKEY h;
        if (RegOpenKeyExW(HKEY_CURRENT_USER, DE[k], 0, KEY_ALL_ACCESS | VISTAS[v], &h)) continue;
        RegDeleteTreeW(h, CLAVE);
        RegCloseKey(h);
    }
    return true;
}

STDAPI DllGetClassObject(REFCLSID c, REFIID i, void **p) {
    if (c == CLSID_CAMARA && !huerfana()) return g_fabrica.QueryInterface(i, p);
    if (p) *p = 0;
    return CLASS_E_CLASSNOTAVAILABLE;
}
STDAPI DllCanUnloadNow() { return g_vivos ? S_FALSE : S_OK; }

static LONG poner(HKEY k, const wchar_t *n, const wchar_t *v) { return RegSetValueExW(k, n, 0, REG_SZ, (const BYTE *)v, (DWORD)(wcslen(v) + 1) * 2); }

static HRESULT mapa(bool si) {            // que salga en la lista de cámaras
    IFilterMapper2 *m = 0;
    HRESULT i = CoInitialize(0), r = CoCreateInstance(CLSID_FilterMapper2, 0, CLSCTX_INPROC_SERVER, IID_IFilterMapper2, (void **)&m);
    if (SUCCEEDED(r)) {
        m->UnregisterFilter(&CLSID_VideoInputDeviceCategory, 0, CLSID_CAMARA);
        if (si) {
            REGPINTYPES t[N_FORM];
            for (int k = 0; k < N_FORM; k++) { t[k].clsMajorType = &MEDIATYPE_Video; t[k].clsMinorType = SUBS[k]; }
            REGFILTERPINS p;
            memset(&p, 0, sizeof p);
            p.strName = (LPWSTR)L"Video";
            p.bOutput = TRUE;
            p.clsConnectsToFilter = &CLSID_NULL;
            p.nMediaTypes = N_FORM;
            p.lpMediaType = t;
            REGFILTER2 f;
            memset(&f, 0, sizeof f);
            f.dwVersion = 1;
            f.dwMerit = MERIT_DO_NOT_USE;
            f.cPins = 1;
            f.rgPins = &p;
            r = m->RegisterFilter(CLSID_CAMARA, NOMBRE, 0, &CLSID_VideoInputDeviceCategory, 0, &f);
        }
        m->Release();
    }
    if (SUCCEEDED(i)) CoUninitialize();
    return r;
}

STDAPI DllUnregisterServer() {
    wchar_t k[80];
    wcscpy(k, L"CLSID\\" CLAVE);
    mapa(false);
    RegDeleteTreeW(HKEY_CLASSES_ROOT, k);
    return S_OK;
}

STDAPI DllRegisterServer() {
    wchar_t yo[MAX_PATH];
    HKEY k = 0, s = 0;
    if (!GetModuleFileNameW(g_dll, yo, MAX_PATH)) return SELFREG_E_CLASS;
    LONG e = RegCreateKeyExW(HKEY_CLASSES_ROOT, L"CLSID\\" CLAVE, 0, 0, 0, KEY_ALL_ACCESS, 0, &k, 0);
    if (!e) e = poner(k, 0, NOMBRE);
    if (!e) e = RegCreateKeyExW(k, L"InprocServer32", 0, 0, 0, KEY_ALL_ACCESS, 0, &s, 0);
    if (!e) e = poner(s, 0, yo);
    if (!e) e = poner(s, L"ThreadingModel", L"Both");
    if (s) RegCloseKey(s);
    if (k) RegCloseKey(k);
    return e ? HRESULT_FROM_WIN32(e) : mapa(true);
}

/** regsvr32 /i:user: todo lo que iría a HKEY_CLASSES_ROOT, a lo de este usuario (no hace falta ser administrador). */
STDAPI DllInstall(BOOL si, LPCWSTR que) {
    bool mio = que && !_wcsicmp(que, L"user");
    HKEY k = 0;
    if (mio) {
        LONG e = RegCreateKeyExW(HKEY_CURRENT_USER, L"Software\\Classes", 0, 0, 0, KEY_ALL_ACCESS, 0, &k, 0);
        if (!e) e = RegOverridePredefKey(HKEY_CLASSES_ROOT, k);
        if (e) return HRESULT_FROM_WIN32(e);
    }
    HRESULT r = si ? DllRegisterServer() : DllUnregisterServer();
    if (mio) { RegOverridePredefKey(HKEY_CLASSES_ROOT, 0); RegCloseKey(k); }
    return r;
}

extern "C" BOOL WINAPI DllMain(HINSTANCE h, DWORD que, LPVOID) {
    if (que == DLL_PROCESS_ATTACH) { g_dll = h; DisableThreadLibraryCalls(h); }
    return TRUE;
}
