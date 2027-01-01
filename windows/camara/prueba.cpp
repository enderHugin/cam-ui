// prueba.cpp
// (camara.yml) Un programa cualquiera que usa cámaras de DirectShow, como los de videollamadas: las lista, abre una, la
// tiene en marcha unos segundos y dice qué le ha llegado. Se compila en 32 y en 64 bits.
//   prueba.exe "cam-ui" 1280 720 YUY2 3 foto.bmp     (0 0 - : el tamaño y formato de fábrica)
#define NO_DSHOW_STRSAFE
#include <windows.h>
#include <dshow.h>
#include <qedit.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const GUID GRAB = {0xC1F400A0, 0x3F08, 0x11d3, {0x9F, 0x0B, 0x00, 0x60, 0x08, 0x03, 0x9E, 0x37}};
static const GUID NULO = {0xC1F400A4, 0x3F08, 0x11d3, {0x9F, 0x0B, 0x00, 0x60, 0x08, 0x03, 0x9E, 0x37}};
static const GUID IGRAB = {0x6B652FFF, 0x11FE, 0x4fce, {0x92, 0xAD, 0x02, 0x66, 0xB5, 0xD7, 0xC7, 0x8F}};
static const GUID ICB = {0x0579154A, 0x2B53, 0x4994, {0xB0, 0xD0, 0xE7, 0x73, 0x14, 0x8E, 0xFF, 0x85}};
static LONG g_n, g_len; static BYTE *g_b; static double g_t0, g_t1;
static double ahora() { LARGE_INTEGER f, t; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t); return (double)t.QuadPart / f.QuadPart; }
class Oye : public ISampleGrabberCB {
public:
    STDMETHODIMP QueryInterface(REFIID i, void **p) { if (i == IID_IUnknown || i == ICB) { *p = this; return S_OK; } *p = 0; return E_NOINTERFACE; }
    STDMETHODIMP_(ULONG) AddRef() { return 2; }
    STDMETHODIMP_(ULONG) Release() { return 1; }
    STDMETHODIMP SampleCB(double, IMediaSample *) { return S_OK; }
    STDMETHODIMP BufferCB(double, BYTE *b, long n) { g_t1 = ahora(); if (!g_n++) g_t0 = g_t1; if (!g_b) g_b = (BYTE *)malloc(n); if (!g_len) g_len = n; memcpy(g_b, b, g_len < n ? g_len : n); return S_OK; }
};
#define VA(x) do { HRESULT r_ = (x); if (FAILED(r_)) { printf("FALLO %s: 0x%08lx\n", #x, (unsigned long)r_); return 1; } } while (0)

int main(int c, char **a) {
    setvbuf(stdout, 0, _IONBF, 0);
    printf("programa de %d bits\n", (int)sizeof(void *) * 8);
    VA(CoInitializeEx(0, COINIT_MULTITHREADED));
    ICreateDevEnum *de = 0; IEnumMoniker *em = 0; IMoniker *m = 0; IBaseFilter *cam = 0;
    VA(CoCreateInstance(CLSID_SystemDeviceEnum, 0, CLSCTX_INPROC_SERVER, IID_ICreateDevEnum, (void **)&de));
    if (de->CreateClassEnumerator(CLSID_VideoInputDeviceCategory, &em, 0) == S_OK) while (em->Next(1, &m, 0) == S_OK) {
        IPropertyBag *b = 0; VARIANT v; VariantInit(&v); char n[200] = "";
        if (SUCCEEDED(m->BindToStorage(0, 0, IID_IPropertyBag, (void **)&b)) && SUCCEEDED(b->Read(L"FriendlyName", &v, 0))) WideCharToMultiByte(CP_UTF8, 0, v.bstrVal, -1, n, 200, 0, 0);
        printf("  cámara: %s\n", n);
        if (c > 1 && !cam && !strcmp(n, a[1])) VA(m->BindToObject(0, 0, IID_IBaseFilter, (void **)&cam));
        if (b) b->Release();
        m->Release();
    }
    if (!cam) { printf("no está\n"); return 2; }
    IGraphBuilder *g = 0; ICaptureGraphBuilder2 *cg = 0; IBaseFilter *gr = 0, *nu = 0; ISampleGrabber *sg = 0; IMediaControl *mc = 0; IAMStreamConfig *sc = 0;
    VA(CoCreateInstance(CLSID_FilterGraph, 0, CLSCTX_INPROC_SERVER, IID_IGraphBuilder, (void **)&g));
    VA(CoCreateInstance(CLSID_CaptureGraphBuilder2, 0, CLSCTX_INPROC_SERVER, IID_ICaptureGraphBuilder2, (void **)&cg));
    VA(cg->SetFiltergraph(g));
    VA(g->AddFilter(cam, L"cam"));
    VA(CoCreateInstance(GRAB, 0, CLSCTX_INPROC_SERVER, IID_IBaseFilter, (void **)&gr));
    VA(CoCreateInstance(NULO, 0, CLSCTX_INPROC_SERVER, IID_IBaseFilter, (void **)&nu));
    VA(g->AddFilter(gr, L"g")); VA(g->AddFilter(nu, L"n"));
    VA(gr->QueryInterface(IGRAB, (void **)&sg));
    VA(cg->FindInterface(&PIN_CATEGORY_CAPTURE, &MEDIATYPE_Video, cam, IID_IAMStreamConfig, (void **)&sc));
    int w = c > 2 ? atoi(a[2]) : 0, h = c > 3 ? atoi(a[3]) : 0, N = 0, T = 0, elegido = 0;
    const char *f = c > 4 ? a[4] : "-";
    VA(sc->GetNumberOfCapabilities(&N, &T));
    printf("  ofrece %d formatos:", N);
    for (int k = 0; k < N; k++) {
        AM_MEDIA_TYPE *t = 0; VIDEO_STREAM_CONFIG_CAPS cc;
        VA(sc->GetStreamCaps(k, &t, (BYTE *)&cc));
        BITMAPINFOHEADER &b = ((VIDEOINFOHEADER *)t->pbFormat)->bmiHeader;
        char q[5] = "RGB"; if (b.biCompression) memcpy(q, &b.biCompression, 4);
        if (k % 4 == 0) printf(" %ldx%ld", b.biWidth, b.biHeight);
        if (w && !elegido && b.biWidth == w && b.biHeight == h && !strcmp(q, f)) { VA(sc->SetFormat(t)); elegido = 1; }
        CoTaskMemFree(t->pbFormat); CoTaskMemFree(t);
    }
    printf("\n");
    if (w && !elegido) { printf("no ofrece eso\n"); return 3; }
    sg->SetBufferSamples(FALSE); sg->SetOneShot(FALSE);
    static Oye oye; VA(sg->SetCallback(&oye, 1));
    VA(cg->RenderStream(&PIN_CATEGORY_CAPTURE, &MEDIATYPE_Video, cam, gr, nu));
    AM_MEDIA_TYPE t; VA(sg->GetConnectedMediaType(&t));
    BITMAPINFOHEADER b = ((VIDEOINFOHEADER *)t.pbFormat)->bmiHeader;
    char q[5] = "RGB"; if (b.biCompression) memcpy(q, &b.biCompression, 4);
    VA(g->QueryInterface(IID_IMediaControl, (void **)&mc));
    for (int vuelta = 0; vuelta < 2; vuelta++) { // (parar y volver a empezar, como al apagar y encender la cámara en la llamada)
        g_n = 0;
        VA(mc->Run());
        Sleep((c > 5 ? atoi(a[5]) : 3) * 1000);
        if (vuelta) { LONG n = g_n; VA(mc->Pause()); Sleep(400); n = g_n - n; VA(mc->Run()); Sleep(600); if (n > 3 || g_n < 10) { printf("la pausa: %ld\n", n); return 5; } }
        VA(mc->Stop());
        printf("  %ldx%ld %s: %ld imágenes, %.1f por segundo\n", b.biWidth, b.biHeight, q, g_n, g_n > 1 ? (g_n - 1) / (g_t1 - g_t0) : 0);
    }
    if (c > 6 && g_b) { FILE *o = fopen(a[6], "wb"); fprintf(o, "%ld %ld %s\n", b.biWidth, b.biHeight, q); fwrite(g_b, 1, g_len, o); fclose(o); }
    mc->Release(); sc->Release(); sg->Release(); g->RemoveFilter(cam); cam->Release();
    printf(g_n ? "OK\n" : "no llega nada\n");
    return g_n ? 0 : 4;
}
