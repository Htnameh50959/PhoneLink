// "PhoneLink Camera": a DirectShow camera that shows what the PhoneLink app writes into shared memory.
// Zoom, Teams, Chrome, OBS and others load this into their own process, so it does as little as possible
// and needs nothing but Windows. Build: camera/build.sh
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS_NO
#include <initguid.h>
#include <windows.h>
#include <olectl.h>
#include <dshow.h>
#include <dvdmedia.h>
#include <ks.h>
#include <ksmedia.h>
#include <ksproxy.h>

// {6E0B5C52-7A0D-4B3B-9C55-3F1C2A8E9D41}
DEFINE_GUID(CLSID_PhoneCamera, 0x6e0b5c52, 0x7a0d, 0x4b3b, 0x9c, 0x55, 0x3f, 0x1c, 0x2a, 0x8e, 0x9d, 0x41);
static const GUID YUY2 = {0x32595559, 0, 0x10, {0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71}}, NV12 = {0x3231564e, 0, 0x10, {0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71}};
static const wchar_t NAME[] = L"PhoneLink Camera", PIN[] = L"Capture";
static HMODULE g_dll; static LONG g_objects;

static const struct { int w, h; } SIZES[] = {{1280, 720}, {1920, 1080}, {960, 540}, {640, 480}, {640, 360}};
static const int FORMATS = 2 * ARRAYSIZE(SIZES), MIN_FPS = 5, MAX_FPS = 60;
static const REFERENCE_TIME SECOND = 10000000;

// ---------------------------------------------------------------- the picture
struct Shared { DWORD magic; volatile LONG seq; DWORD w, h; ULONGLONG tick; BYTE rest[40]; };      // then w*h pixels, blue green red -, top row first
static const DWORD MAGIC = 0x4D434C50, MOST = 1920 * 1080 * 4;

class Picture {
    HANDLE map = 0; const Shared *view = 0; BYTE *copy = 0; int w = 0, h = 0; ULONGLONG tried = 0;
    void close() { if (view) UnmapViewOfFile(view); if (map) CloseHandle(map); view = 0; map = 0; }
public:
    ~Picture() { close(); if (copy) HeapFree(GetProcessHeap(), 0, copy); }
    bool fresh() {      // a picture from the last two seconds, copied out whole
        ULONGLONG now = GetTickCount64();
        if (view && (LONGLONG)(now - view->tick) > 2000 && now - tried > 1000) close();        // the app may have started again with new memory
        if (!view) {
            if (now - tried < 500) return false; tried = now; map = OpenFileMappingW(FILE_MAP_READ, FALSE, L"Local\\PhoneLinkCamera"); if (!map) return false;
            view = (const Shared *)MapViewOfFile(map, FILE_MAP_READ, 0, 0, sizeof(Shared) + MOST); if (!view) { close(); return false; }
        }
        if (view->magic != MAGIC || (LONGLONG)(now - view->tick) > 2000) return false;
        if (!copy && !(copy = (BYTE *)HeapAlloc(GetProcessHeap(), 0, MOST))) return false;
        for (int go = 0; go < 20; go++) {
            LONG a = view->seq; MemoryBarrier(); DWORD pw = view->w, ph = view->h;
            if (!(a & 1) && pw && ph && pw <= 1920 && ph <= 1920 && (ULONGLONG)pw * ph * 4 <= MOST) { CopyMemory(copy, view + 1, pw * ph * 4); MemoryBarrier(); if (view->seq == a) { w = pw; h = ph; return true; } }
            Sleep(1);
        }
        return w > 0;       // written to all the time: the last whole one will do
    }
    static int clamp(int v) { return v < 0 ? 0 : v > 255 ? 255 : v; }
    // the picture as large as fits, on black
    void draw(BYTE *out, int ow, int oh, bool nv12, bool on) {
        int dw = 0, dh = 0; if (on) { dw = ow; dh = (int)((LONGLONG)h * ow / w); if (dh > oh) { dh = oh; dw = (int)((LONGLONG)w * oh / h); } dw &= ~1; dh &= ~1; }
        int x0 = ((ow - dw) / 2) & ~1, y0 = ((oh - dh) / 2) & ~1; BYTE *uv = out + ow * oh;
        for (int y = 0; y < oh; y++) {
            BYTE *row = nv12 ? out + y * ow : out + y * ow * 2, *c = uv + (y / 2) * ow; bool in = y >= y0 && y < y0 + dh; const BYTE *src = in ? copy + ((LONGLONG)(y - y0) * h / dh) * w * 4 : 0;
            if (!in) { if (nv12) { FillMemory(row, ow, 16); if (!(y & 1)) FillMemory(c, ow, 128); } else for (int x = 0; x < ow; x++) { row[x * 2] = 16; row[x * 2 + 1] = 128; } continue; }
            for (int x = 0; x < ow; x += 2) {
                int Y0 = 16, Y1 = 16, U = 128, V = 128;
                if (x >= x0 && x < x0 + dw) {
                    const BYTE *a = src + ((LONGLONG)(x - x0) * w / dw) * 4, *b = src + ((LONGLONG)(x + 1 - x0) * w / dw) * 4; int r = a[2] + b[2], g = a[1] + b[1], l = a[0] + b[0];     // BT.601, as cameras do
                    Y0 = ((66 * a[2] + 129 * a[1] + 25 * a[0] + 128) >> 8) + 16; Y1 = ((66 * b[2] + 129 * b[1] + 25 * b[0] + 128) >> 8) + 16;
                    U = clamp(((-38 * r - 74 * g + 112 * l + 256) >> 9) + 128); V = clamp(((112 * r - 94 * g - 18 * l + 256) >> 9) + 128);
                }
                if (nv12) { row[x] = Y0; row[x + 1] = Y1; if (!(y & 1)) { c[x] = U; c[x + 1] = V; } } else { row[x * 2] = Y0; row[x * 2 + 1] = U; row[x * 2 + 2] = Y1; row[x * 2 + 3] = V; }
            }
        }
    }
};

// ---------------------------------------------------------------- media types
static void freeType(AM_MEDIA_TYPE &t) { if (t.pbFormat) CoTaskMemFree(t.pbFormat); if (t.pUnk) t.pUnk->Release(); ZeroMemory(&t, sizeof t); }
static HRESULT copyType(AM_MEDIA_TYPE &to, const AM_MEDIA_TYPE &from) {
    to = from; to.pUnk = 0; if (from.cbFormat && from.pbFormat) { to.pbFormat = (BYTE *)CoTaskMemAlloc(from.cbFormat); if (!to.pbFormat) { to.cbFormat = 0; return E_OUTOFMEMORY; } CopyMemory(to.pbFormat, from.pbFormat, from.cbFormat); } else { to.pbFormat = 0; to.cbFormat = 0; }
    return S_OK;
}
static HRESULT makeType(AM_MEDIA_TYPE &t, int i, REFERENCE_TIME frame = SECOND / 30) {
    int w = SIZES[i % ARRAYSIZE(SIZES)].w, h = SIZES[i % ARRAYSIZE(SIZES)].h; bool nv12 = i >= (int)ARRAYSIZE(SIZES); ZeroMemory(&t, sizeof t);
    VIDEOINFOHEADER *v = (VIDEOINFOHEADER *)CoTaskMemAlloc(sizeof *v); if (!v) return E_OUTOFMEMORY; ZeroMemory(v, sizeof *v); int bits = nv12 ? 12 : 16; DWORD size = w * h * bits / 8;
    SetRect(&v->rcSource, 0, 0, w, h); v->rcTarget = v->rcSource; v->AvgTimePerFrame = frame; v->dwBitRate = (DWORD)(size * 8 * (SECOND / frame));
    v->bmiHeader.biSize = sizeof v->bmiHeader; v->bmiHeader.biWidth = w; v->bmiHeader.biHeight = h; v->bmiHeader.biPlanes = 1; v->bmiHeader.biBitCount = bits; v->bmiHeader.biCompression = (nv12 ? NV12 : YUY2).Data1; v->bmiHeader.biSizeImage = size;
    t.majortype = MEDIATYPE_Video; t.subtype = nv12 ? NV12 : YUY2; t.bFixedSizeSamples = TRUE; t.lSampleSize = size; t.formattype = FORMAT_VideoInfo; t.cbFormat = sizeof *v; t.pbFormat = (BYTE *)v; return S_OK;
}
// which of our formats this is, or -1
static int which(const AM_MEDIA_TYPE *t) {
    if (!t || t->majortype != MEDIATYPE_Video || t->formattype != FORMAT_VideoInfo || t->cbFormat < sizeof(VIDEOINFOHEADER) || !t->pbFormat) return -1; const BITMAPINFOHEADER &b = ((VIDEOINFOHEADER *)t->pbFormat)->bmiHeader; bool nv12 = t->subtype == NV12; if (!nv12 && t->subtype != YUY2) return -1;
    for (int i = 0; i < (int)ARRAYSIZE(SIZES); i++) if (SIZES[i].w == b.biWidth && SIZES[i].h == (b.biHeight < 0 ? -b.biHeight : b.biHeight)) return i + (nv12 ? ARRAYSIZE(SIZES) : 0);
    return -1;
}

struct Lock { CRITICAL_SECTION &c; Lock(CRITICAL_SECTION &x) : c(x) { EnterCriticalSection(&c); } ~Lock() { LeaveCriticalSection(&c); } };
#define COUNTED(first) LONG refs = 1; STDMETHODIMP_(ULONG) AddRef() override { return InterlockedIncrement(&refs); } STDMETHODIMP_(ULONG) Release() override { LONG n = InterlockedDecrement(&refs); if (!n) delete this; return n; }

class Types : public IEnumMediaTypes {
    int at;
public:
    Types(int a = 0) : at(a) { InterlockedIncrement(&g_objects); } virtual ~Types() { InterlockedDecrement(&g_objects); } COUNTED()
    STDMETHODIMP QueryInterface(REFIID i, void **o) override { if (!o) return E_POINTER; if (i == IID_IUnknown || i == IID_IEnumMediaTypes) { *o = this; AddRef(); return S_OK; } *o = 0; return E_NOINTERFACE; }
    STDMETHODIMP Next(ULONG n, AM_MEDIA_TYPE **t, ULONG *got) override {
        if (!t || (n > 1 && !got)) return E_POINTER; ULONG k = 0;
        for (; k < n && at < FORMATS; k++, at++) { t[k] = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE)); if (!t[k] || FAILED(makeType(*t[k], at))) { if (t[k]) CoTaskMemFree(t[k]); break; } }
        if (got) *got = k; return k == n ? S_OK : S_FALSE;
    }
    STDMETHODIMP Skip(ULONG n) override { if (n > (ULONG)(FORMATS - at)) { at = FORMATS; return S_FALSE; } at += n; return S_OK; }
    STDMETHODIMP Reset() override { at = 0; return S_OK; }
    STDMETHODIMP Clone(IEnumMediaTypes **o) override { if (!o) return E_POINTER; *o = new Types(at); return S_OK; }
};

class Pins : public IEnumPins {
    IPin *pin; bool done;
public:
    Pins(IPin *p, bool d = false) : pin(p), done(d) { pin->AddRef(); InterlockedIncrement(&g_objects); } virtual ~Pins() { pin->Release(); InterlockedDecrement(&g_objects); } COUNTED()
    STDMETHODIMP QueryInterface(REFIID i, void **o) override { if (!o) return E_POINTER; if (i == IID_IUnknown || i == IID_IEnumPins) { *o = this; AddRef(); return S_OK; } *o = 0; return E_NOINTERFACE; }
    STDMETHODIMP Next(ULONG n, IPin **p, ULONG *got) override { if (!p || (n > 1 && !got)) return E_POINTER; ULONG k = 0; if (n && !done) { *p = pin; pin->AddRef(); done = true; k = 1; } if (got) *got = k; return k == n ? S_OK : S_FALSE; }
    STDMETHODIMP Skip(ULONG n) override { if (!n) return S_OK; bool was = done; done = true; return n == 1 && !was ? S_OK : S_FALSE; }
    STDMETHODIMP Reset() override { done = false; return S_OK; }
    STDMETHODIMP Clone(IEnumPins **o) override { if (!o) return E_POINTER; *o = new Pins(pin, done); return S_OK; }
};

// ---------------------------------------------------------------- the camera: one filter with one pin, counted together
class Camera : public IBaseFilter {
    LONG refs = 1; CRITICAL_SECTION gate; FILTER_STATE state = State_Stopped; IFilterGraph *graph = 0; IReferenceClock *clock = 0; REFERENCE_TIME start = 0; wchar_t name[128] = {};
    class Out : public IPin, public IAMStreamConfig, public IKsPropertySet {
    public:
        Camera *cam; IPin *peer = 0; IMemInputPin *in = 0; IMemAllocator *pool = 0; AM_MEDIA_TYPE type = {}; int chosen = -1; REFERENCE_TIME frame = SECOND / 30; HANDLE thread = 0, stop = CreateEventW(0, TRUE, FALSE, 0);
        virtual ~Out() { cut(); CloseHandle(stop); }
        STDMETHODIMP_(ULONG) AddRef() override { return cam->AddRef(); } STDMETHODIMP_(ULONG) Release() override { return cam->Release(); }
        STDMETHODIMP QueryInterface(REFIID i, void **o) override {
            if (!o) return E_POINTER; if (i == IID_IUnknown || i == IID_IPin) *o = (IPin *)this; else if (i == IID_IAMStreamConfig) *o = (IAMStreamConfig *)this; else if (i == IID_IKsPropertySet) *o = (IKsPropertySet *)this; else { *o = 0; return E_NOINTERFACE; } AddRef(); return S_OK;
        }
        void cut() { if (pool) { pool->Decommit(); pool->Release(); } if (in) in->Release(); if (peer) peer->Release(); pool = 0; in = 0; peer = 0; freeType(type); }
        static REFERENCE_TIME paced(const AM_MEDIA_TYPE *t) { REFERENCE_TIME f = ((VIDEOINFOHEADER *)t->pbFormat)->AvgTimePerFrame; return f < SECOND / MAX_FPS ? (f <= 0 ? SECOND / 30 : SECOND / MAX_FPS) : f > SECOND / MIN_FPS ? SECOND / MIN_FPS : f; }
        HRESULT tryType(IPin *to, const AM_MEDIA_TYPE *t) {
            if (which(t) < 0) return VFW_E_TYPE_NOT_ACCEPTED; HRESULT r = to->ReceiveConnection(this, t); if (FAILED(r)) return r;
            peer = to; peer->AddRef(); copyType(type, *t); frame = paced(t); r = to->QueryInterface(IID_IMemInputPin, (void **)&in);
            if (SUCCEEDED(r)) {
                ALLOCATOR_PROPERTIES want = {}, got; in->GetAllocatorRequirements(&want); LONG size = ((VIDEOINFOHEADER *)type.pbFormat)->bmiHeader.biWidth * abs(((VIDEOINFOHEADER *)type.pbFormat)->bmiHeader.biHeight) * (type.subtype == NV12 ? 12 : 16) / 8;
                if (want.cBuffers < 3) want.cBuffers = 3; if (want.cbBuffer < size) want.cbBuffer = size; if (want.cbAlign < 1) want.cbAlign = 1;
                if (FAILED(in->GetAllocator(&pool)) || FAILED(pool->SetProperties(&want, &got)) || got.cbBuffer < size) { if (pool) pool->Release(); pool = 0; r = CoCreateInstance(CLSID_MemoryAllocator, 0, CLSCTX_INPROC_SERVER, IID_IMemAllocator, (void **)&pool); if (SUCCEEDED(r)) r = pool->SetProperties(&want, &got); }
                if (SUCCEEDED(r)) r = in->NotifyAllocator(pool, FALSE);
            }
            if (FAILED(r)) { to->Disconnect(); cut(); } return r;
        }
        // IPin
        STDMETHODIMP Connect(IPin *to, const AM_MEDIA_TYPE *t) override {
            if (!to) return E_POINTER; Lock l(cam->gate); if (peer) return VFW_E_ALREADY_CONNECTED; if (cam->state != State_Stopped) return VFW_E_NOT_STOPPED;
            if (t && t->pbFormat && t->formattype != GUID_NULL) return tryType(to, t);
            HRESULT r = VFW_E_NO_ACCEPTABLE_TYPES;
            for (int i = chosen >= 0 ? chosen : 0; i < FORMATS; i++) { AM_MEDIA_TYPE m; if (FAILED(makeType(m, i, frame))) return E_OUTOFMEMORY; bool fits = !t || ((t->majortype == GUID_NULL || t->majortype == m.majortype) && (t->subtype == GUID_NULL || t->subtype == m.subtype)); r = fits ? tryType(to, &m) : r; freeType(m); if (SUCCEEDED(r) || chosen >= 0) break; }
            return SUCCEEDED(r) ? S_OK : r;
        }
        STDMETHODIMP ReceiveConnection(IPin *, const AM_MEDIA_TYPE *) override { return E_UNEXPECTED; }
        STDMETHODIMP Disconnect() override { Lock l(cam->gate); if (cam->state != State_Stopped) return VFW_E_NOT_STOPPED; if (!peer) return S_FALSE; cut(); return S_OK; }
        STDMETHODIMP ConnectedTo(IPin **p) override { if (!p) return E_POINTER; Lock l(cam->gate); *p = peer; if (!peer) return VFW_E_NOT_CONNECTED; peer->AddRef(); return S_OK; }
        STDMETHODIMP ConnectionMediaType(AM_MEDIA_TYPE *t) override { if (!t) return E_POINTER; Lock l(cam->gate); if (!peer) { ZeroMemory(t, sizeof *t); return VFW_E_NOT_CONNECTED; } return copyType(*t, type); }
        STDMETHODIMP QueryPinInfo(PIN_INFO *i) override { if (!i) return E_POINTER; i->pFilter = cam; cam->AddRef(); i->dir = PINDIR_OUTPUT; lstrcpynW(i->achName, PIN, 128); return S_OK; }
        STDMETHODIMP QueryDirection(PIN_DIRECTION *d) override { if (!d) return E_POINTER; *d = PINDIR_OUTPUT; return S_OK; }
        STDMETHODIMP QueryId(LPWSTR *s) override { if (!s) return E_POINTER; *s = (LPWSTR)CoTaskMemAlloc(sizeof PIN); if (!*s) return E_OUTOFMEMORY; CopyMemory(*s, PIN, sizeof PIN); return S_OK; }
        STDMETHODIMP QueryAccept(const AM_MEDIA_TYPE *t) override { return which(t) >= 0 ? S_OK : S_FALSE; }
        STDMETHODIMP EnumMediaTypes(IEnumMediaTypes **e) override { if (!e) return E_POINTER; *e = new Types(); return S_OK; }
        STDMETHODIMP QueryInternalConnections(IPin **, ULONG *) override { return E_NOTIMPL; }
        STDMETHODIMP EndOfStream() override { return E_UNEXPECTED; } STDMETHODIMP BeginFlush() override { return E_UNEXPECTED; } STDMETHODIMP EndFlush() override { return E_UNEXPECTED; } STDMETHODIMP NewSegment(REFERENCE_TIME, REFERENCE_TIME, double) override { return S_OK; }
        // IAMStreamConfig
        STDMETHODIMP SetFormat(AM_MEDIA_TYPE *t) override {
            Lock l(cam->gate); if (cam->state != State_Stopped) return VFW_E_NOT_STOPPED; if (!t) { chosen = -1; return S_OK; } int i = which(t); if (i < 0) return VFW_E_INVALIDMEDIATYPE; chosen = i; frame = paced(t);
            return peer && cam->graph ? cam->graph->Reconnect(this) : S_OK;
        }
        STDMETHODIMP GetFormat(AM_MEDIA_TYPE **t) override { if (!t) return E_POINTER; Lock l(cam->gate); *t = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE)); if (!*t) return E_OUTOFMEMORY; return peer ? copyType(**t, type) : makeType(**t, chosen < 0 ? 0 : chosen, frame); }
        STDMETHODIMP GetNumberOfCapabilities(int *n, int *size) override { if (!n || !size) return E_POINTER; *n = FORMATS; *size = sizeof(VIDEO_STREAM_CONFIG_CAPS); return S_OK; }
        STDMETHODIMP GetStreamCaps(int i, AM_MEDIA_TYPE **t, BYTE *caps) override {
            if (!t || !caps) return E_POINTER; if (i < 0) return E_INVALIDARG; if (i >= FORMATS) return S_FALSE; *t = (AM_MEDIA_TYPE *)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE)); if (!*t) return E_OUTOFMEMORY; HRESULT r = makeType(**t, i); if (FAILED(r)) { CoTaskMemFree(*t); *t = 0; return r; }
            VIDEO_STREAM_CONFIG_CAPS &c = *(VIDEO_STREAM_CONFIG_CAPS *)caps; ZeroMemory(&c, sizeof c); SIZE s = {SIZES[i % ARRAYSIZE(SIZES)].w, SIZES[i % ARRAYSIZE(SIZES)].h}; c.guid = FORMAT_VideoInfo; c.InputSize = c.MinCroppingSize = c.MaxCroppingSize = c.MinOutputSize = c.MaxOutputSize = s; c.CropGranularityX = c.CropGranularityY = 1; c.OutputGranularityX = c.OutputGranularityY = 1;
            c.MinFrameInterval = SECOND / MAX_FPS; c.MaxFrameInterval = SECOND / MIN_FPS; c.MinBitsPerSecond = (*t)->lSampleSize * 8 * MIN_FPS; LONGLONG most = (LONGLONG)(*t)->lSampleSize * 8 * MAX_FPS; c.MaxBitsPerSecond = most > 0x7fffffff ? 0x7fffffff : (LONG)most; return S_OK;
        }
        // IKsPropertySet: says that this pin is a camera's
        STDMETHODIMP Set(REFGUID, DWORD, void *, DWORD, void *, DWORD) override { return E_NOTIMPL; }
        STDMETHODIMP Get(REFGUID set, DWORD id, void *, DWORD, void *data, DWORD size, DWORD *got) override { if (set != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED; if (id != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED; if (got) *got = sizeof(GUID); if (!data) return got ? S_OK : E_POINTER; if (size < sizeof(GUID)) return E_UNEXPECTED; *(GUID *)data = PIN_CATEGORY_CAPTURE; return S_OK; }
        STDMETHODIMP QuerySupported(REFGUID set, DWORD id, DWORD *how) override { if (set != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED; if (id != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED; if (how) *how = KSPROPERTY_SUPPORT_GET; return S_OK; }

        void begin() { if (thread || !peer) return; ResetEvent(stop); pool->Commit(); thread = CreateThread(0, 0, run, this, 0, 0); }
        void end() { if (!thread) return; SetEvent(stop); pool->Decommit(); WaitForSingleObject(thread, INFINITE); CloseHandle(thread); thread = 0; }
        static DWORD WINAPI run(void *p) { CoInitializeEx(0, COINIT_MULTITHREADED); ((Out *)p)->loop(); CoUninitialize(); return 0; }
        void loop() {
            Picture *pic = new Picture(); VIDEOINFOHEADER *v = (VIDEOINFOHEADER *)type.pbFormat; int w = v->bmiHeader.biWidth, h = abs(v->bmiHeader.biHeight); bool nv12 = type.subtype == NV12, first = true; LONG size = w * h * (nv12 ? 12 : 16) / 8; LARGE_INTEGER hz, t0, t; QueryPerformanceFrequency(&hz); QueryPerformanceCounter(&t0); LONGLONG n = 0;
            while (WaitForSingleObject(stop, 0) == WAIT_TIMEOUT) {
                if (cam->state != State_Running) { Sleep(5); continue; }        // a live camera sends nothing while paused
                IMediaSample *s; if (FAILED(pool->GetBuffer(&s, 0, 0, 0))) break; BYTE *data; s->GetPointer(&data); pic->draw(data, w, h, nv12, pic->fresh()); s->SetActualDataLength(size);
                REFERENCE_TIME at = 0; if (cam->state == State_Running && cam->clock && SUCCEEDED(cam->clock->GetTime(&at))) { at -= cam->start; if (at < 0) at = 0; REFERENCE_TIME to = at + frame; s->SetTime(&at, &to); } else s->SetTime(0, 0);
                s->SetSyncPoint(TRUE); s->SetDiscontinuity(first); first = false; HRESULT r = in->Receive(s); s->Release(); if (r != S_OK) break;
                n++; QueryPerformanceCounter(&t); LONGLONG due = n * frame / 10000, now = (t.QuadPart - t0.QuadPart) * 1000 / hz.QuadPart; if (now - due > 500) { t0 = t; n = 0; } else if (due > now && WaitForSingleObject(stop, (DWORD)(due - now)) == WAIT_OBJECT_0) break;
            }
            delete pic;
        }
    } pin;
public:
    Camera() { InitializeCriticalSection(&gate); pin.cam = this; InterlockedIncrement(&g_objects); }
    virtual ~Camera() { pin.end(); if (clock) clock->Release(); InterlockedDecrement(&g_objects); }
    STDMETHODIMP_(ULONG) AddRef() override { return InterlockedIncrement(&refs); } STDMETHODIMP_(ULONG) Release() override { LONG n = InterlockedDecrement(&refs); if (!n) delete this; return n; }
    STDMETHODIMP QueryInterface(REFIID i, void **o) override { if (!o) return E_POINTER; if (i == IID_IUnknown || i == IID_IPersist || i == IID_IMediaFilter || i == IID_IBaseFilter) { *o = (IBaseFilter *)this; AddRef(); return S_OK; } *o = 0; return E_NOINTERFACE; }
    STDMETHODIMP GetClassID(CLSID *c) override { if (!c) return E_POINTER; *c = CLSID_PhoneCamera; return S_OK; }
    STDMETHODIMP Stop() override { Lock l(gate); pin.end(); state = State_Stopped; return S_OK; }
    STDMETHODIMP Pause() override { Lock l(gate); if (state == State_Stopped) pin.begin(); state = State_Paused; return S_OK; }
    STDMETHODIMP Run(REFERENCE_TIME t) override { Lock l(gate); start = t; if (state == State_Stopped) pin.begin(); state = State_Running; return S_OK; }
    STDMETHODIMP GetState(DWORD, FILTER_STATE *s) override { if (!s) return E_POINTER; *s = state; return state == State_Paused ? VFW_S_CANT_CUE : S_OK; }
    STDMETHODIMP SetSyncSource(IReferenceClock *c) override { Lock l(gate); if (c) c->AddRef(); if (clock) clock->Release(); clock = c; return S_OK; }
    STDMETHODIMP GetSyncSource(IReferenceClock **c) override { if (!c) return E_POINTER; Lock l(gate); *c = clock; if (clock) clock->AddRef(); return S_OK; }
    STDMETHODIMP EnumPins(IEnumPins **e) override { if (!e) return E_POINTER; *e = new Pins(&pin); return S_OK; }
    STDMETHODIMP FindPin(LPCWSTR id, IPin **p) override { if (!p) return E_POINTER; if (id && !lstrcmpW(id, PIN)) { *p = &pin; AddRef(); return S_OK; } *p = 0; return VFW_E_NOT_FOUND; }
    STDMETHODIMP QueryFilterInfo(FILTER_INFO *i) override { if (!i) return E_POINTER; lstrcpynW(i->achName, name, 128); i->pGraph = graph; if (graph) graph->AddRef(); return S_OK; }
    STDMETHODIMP JoinFilterGraph(IFilterGraph *g, LPCWSTR n) override { Lock l(gate); graph = g; lstrcpynW(name, n ? n : L"", 128); return S_OK; }       // not counted: the graph holds us
    STDMETHODIMP QueryVendorInfo(LPWSTR *) override { return E_NOTIMPL; }
};

class Factory : public IClassFactory {
public:
    COUNTED() virtual ~Factory() {}
    STDMETHODIMP QueryInterface(REFIID i, void **o) override { if (!o) return E_POINTER; if (i == IID_IUnknown || i == IID_IClassFactory) { *o = this; AddRef(); return S_OK; } *o = 0; return E_NOINTERFACE; }
    STDMETHODIMP CreateInstance(IUnknown *outer, REFIID i, void **o) override { if (!o) return E_POINTER; *o = 0; if (outer) return CLASS_E_NOAGGREGATION; Camera *c = new Camera(); HRESULT r = c->QueryInterface(i, o); c->Release(); return r; }
    STDMETHODIMP LockServer(BOOL on) override { if (on) InterlockedIncrement(&g_objects); else InterlockedDecrement(&g_objects); return S_OK; }
};

// ---------------------------------------------------------------- registering
// DllInstall(on, L"user") is for this user only and needs no administrator: "regsvr32 /n /i:user".
static HRESULT registered(bool on) {
    wchar_t id[64], key[128], path[MAX_PATH]; StringFromGUID2(CLSID_PhoneCamera, id, 64); lstrcpyW(key, L"CLSID\\"); lstrcatW(key, id); IFilterMapper2 *map = 0; HRESULT r = CoInitializeEx(0, COINIT_APARTMENTTHREADED); bool com = SUCCEEDED(r);
    if (on) {
        GetModuleFileNameW(g_dll, path, MAX_PATH); HKEY k, s; if (RegCreateKeyExW(HKEY_CLASSES_ROOT, key, 0, 0, 0, KEY_WRITE, 0, &k, 0)) return SELFREG_E_CLASS; RegSetValueExW(k, 0, 0, REG_SZ, (const BYTE *)NAME, sizeof NAME); LONG bad = RegCreateKeyExW(k, L"InprocServer32", 0, 0, 0, KEY_WRITE, 0, &s, 0);
        if (!bad) { RegSetValueExW(s, 0, 0, REG_SZ, (const BYTE *)path, (lstrlenW(path) + 1) * 2); RegSetValueExW(s, L"ThreadingModel", 0, REG_SZ, (const BYTE *)L"Both", 10); RegCloseKey(s); } RegCloseKey(k); if (bad) return SELFREG_E_CLASS;
    }
    r = CoCreateInstance(CLSID_FilterMapper2, 0, CLSCTX_INPROC_SERVER, IID_IFilterMapper2, (void **)&map);
    if (SUCCEEDED(r)) {
        map->UnregisterFilter(&CLSID_VideoInputDeviceCategory, NAME, CLSID_PhoneCamera);
        if (on) { REGPINTYPES t[] = {{&MEDIATYPE_Video, &YUY2}, {&MEDIATYPE_Video, &NV12}}; REGFILTERPINS p = {}; p.strName = (LPWSTR)PIN; p.bOutput = TRUE; p.nMediaTypes = 2; p.lpMediaType = t; REGFILTER2 f = {}; f.dwVersion = 1; f.dwMerit = MERIT_DO_NOT_USE; f.cPins = 1; f.rgPins = &p; r = map->RegisterFilter(CLSID_PhoneCamera, NAME, 0, &CLSID_VideoInputDeviceCategory, NAME, &f); }
        map->Release();
    }
    if (!on) RegDeleteTreeW(HKEY_CLASSES_ROOT, key); if (com) CoUninitialize(); return r;
}
extern "C" HRESULT WINAPI DllGetClassObject(REFCLSID c, REFIID i, void **o) { if (c != CLSID_PhoneCamera) return CLASS_E_CLASSNOTAVAILABLE; Factory *f = new Factory(); HRESULT r = f->QueryInterface(i, o); f->Release(); return r; }
extern "C" HRESULT WINAPI DllCanUnloadNow() { return g_objects ? S_FALSE : S_OK; }
extern "C" HRESULT WINAPI DllRegisterServer() { return registered(true); }
extern "C" HRESULT WINAPI DllUnregisterServer() { return registered(false); }
extern "C" HRESULT WINAPI DllInstall(BOOL on, LPCWSTR how) {
    HKEY mine = 0; bool user = how && !lstrcmpiW(how, L"user"); if (user && (RegCreateKeyExW(HKEY_CURRENT_USER, L"Software\\Classes", 0, 0, 0, KEY_ALL_ACCESS, 0, &mine, 0) || RegOverridePredefKey(HKEY_CLASSES_ROOT, mine))) return E_ACCESSDENIED;
    HRESULT r = registered(on); if (user) { RegOverridePredefKey(HKEY_CLASSES_ROOT, 0); RegCloseKey(mine); } return r;
}
BOOL WINAPI DllMain(HINSTANCE h, DWORD why, void *) { if (why == DLL_PROCESS_ATTACH) { g_dll = h; DisableThreadLibraryCalls(h); } return TRUE; }
void *operator new(size_t n) { return HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, n); } void operator delete(void *p) noexcept { if (p) HeapFree(GetProcessHeap(), 0, p); } void operator delete(void *p, size_t) noexcept { if (p) HeapFree(GetProcessHeap(), 0, p); }
