#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <pthread.h>

/*
 * FN Shim for fnOS mediasrv  --  route B: make NVIDIA hardware transcoding work
 * =============================================================================
 *
 * Background
 * ----------
 * For NVIDIA GPUs mediasrv builds its video filter graph as
 *
 *   in(buffersrc)  -- frames ctx on a *Vulkan* device
 *     -> setparams=...
 *     -> scale_vulkan=w=W:h=H:transpose=none:tonemap=T:format=F
 *     -> hwupload=derive_device=cuda
 *     -> out(buffersink) -> NVENC
 *
 * The decoder (NVDEC / hevc_cuvid) produces *CUDA* frames, so mediasrv has to
 * move every decoded frame CUDA -> Vulkan before it can enter the graph.
 *
 * FFmpeg 8.1 cannot do that on this machine:
 *
 *   av_hwframe_transfer_data(dst=Vulkan, src=CUDA)
 *     -> src_ctx->transfer_data_from   == cuda_transfer_data()
 *          returns AVERROR(ENOSYS) as soon as the *destination* frames
 *          context is not a CUDA one      (libavutil/hwcontext_cuda.c)
 *     -> fallback dst_ctx->transfer_data_to == vulkan_transfer_data_to()
 *          only reached when the destination frames ctx is NOT "derived".
 *          NVIDIA also cannot export device-local Vulkan memory as an FD, so
 *          the export path is fragile as well.
 *
 * Result: mediasrv aborts the transcode with "errno -38".
 *
 * What this shim does
 * --------------------
 * 1) The whole NVIDIA filter chain is rewritten into a *pure CUDA* chain
 *
 *      scale_vulkan=...            ->  scale_cuda=...  +  tonemap_cuda=...
 *      hwupload=derive_device=cuda ->  (dropped, the graph is CUDA already)
 *      hwupload@vulkan_upload      ->  hwupload@cuda_upload
 *
 * 2) The graph's hardware frames context is allocated on the *CUDA* device
 *    instead of the Vulkan one, and its pixel format is switched from
 *    AV_PIX_FMT_VULKAN to AV_PIX_FMT_CUDA, so NVDEC output can enter the
 *    graph without any CUDA -> Vulkan copy.
 *
 * 3) Every relevant FFmpeg call is traced, and FFmpeg's own log output is
 *    mirrored into the shim log so the exact failing step is visible.
 *
 * Environment
 * -----------
 *   FN_SHIM_MODE   log | rewrite | off   (default log)
 *   FN_SHIM_LOG    log path               (unset = logging disabled)
 *   FN_SHIM_DEBUG  1 = trace everything + mirror FFmpeg logs (verbose)
 *   FN_SHIM_NODEV  1 = do not touch the device / frames context
 */

/* ------------------------------------------------------------------ */
/* FFmpeg 8.1 struct offsets (x86-64, LP64)                            */
/* ------------------------------------------------------------------ */
#define AVF_FORMAT      116   /* AVFrame.format          */
#define AVF_HWCTX       328   /* AVFrame.hw_frames_ctx   */
#define AVF_WIDTH       104
#define AVF_HEIGHT      108

#define HWFC_FORMAT      60   /* AVHWFramesContext.format     */
#define HWFC_SWFORMAT    64   /* AVHWFramesContext.sw_format  */
#define HWFC_WIDTH       68
#define HWFC_HEIGHT      72
#define HWFC_DEVICE      16   /* AVHWFramesContext.device_ctx */

#define HWDC_TYPE         8   /* AVHWDeviceContext.type       */

#define AV_HWDEVICE_TYPE_CUDA     2
#define AV_HWDEVICE_TYPE_VULKAN  11

typedef struct {
    void        *buffer;
    unsigned char *data;
    size_t       size;
} shim_bufref;

/* ------------------------------------------------------------------ */
/* logging                                                            */
/* ------------------------------------------------------------------ */
static FILE *g_log = NULL;
static int   g_log_done = 0;
static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;

/* Logging is strictly opt-in: the shim stays silent unless FN_SHIM_LOG
 * names a real file (FN_SHIM_LOG=off / unset -> no file is created, so a
 * long-running mediasrv never accumulates a log on disk). */
static void log_init(void)
{
    if (g_log_done) return;
    g_log_done = 1;
    const char *p = getenv("FN_SHIM_LOG");
    if (!p || !*p || strcmp(p, "off") == 0 || strcmp(p, "/dev/null") == 0) return;
    g_log = fopen(p, "a");
    if (g_log) setvbuf(g_log, NULL, _IOLBF, 0);
}

static void shim_log(const char *fmt, ...)
{
    va_list ap;
    log_init();
    if (!g_log) return;
    va_start(ap, fmt);
    pthread_mutex_lock(&g_mu);
    vfprintf(g_log, fmt, ap);
    fflush(g_log);
    pthread_mutex_unlock(&g_mu);
    va_end(ap);
}

/* per frame tracing is very noisy for 4K streams, keep it bounded */
static int g_trace_n = 0;
static int trace_on(void)
{
    const char *t = getenv("FN_SHIM_TRACE");
    if (t && *t == '1') return 1;      /* unbounded tracing on request */
    return (g_trace_n++ % 2000) == 0;  /* otherwise: first call + every 2000th */
}

static const char *mode(void)
{
    const char *m = getenv("FN_SHIM_MODE");
    return m ? m : "log";
}

static int debug_on(void)
{
    const char *d = getenv("FN_SHIM_DEBUG");
    return d && *d == '1';
}

static int rewrite_mode(void)
{
    return strcmp(mode(), "rewrite") == 0;
}

static int dev_swap_enabled(void)
{
    const char *d = getenv("FN_SHIM_NODEV");
    return !(d && *d == '1');
}

/* keep the original (Vulkan) chain for labelled watermark / subtitle graphs */
static int keep_labelled(void)
{
    const char *d = getenv("FN_SHIM_NOWM");
    return d && *d == '1';
}

/*
 * FN_SHIM_SWO=1 -> composite the watermark / subtitle layer on the CPU.
 *
 * Why this exists: overlay_cuda (the fnOS build) refuses any input that
 * carries an alpha plane ("Unsupported main input format: yuva420p" /
 * "Unsupported overlay input format: rgba"), and CUDA frame contexts are
 * single plane, so a PGS bitmap subtitle can never be blended on the GPU.
 * The upstream Vulkan path (scale_vulkan ... watermark=1) would work, but
 * mediasrv only ever creates a CUDA device and FFmpeg 8.1 cannot map a
 * CUDA frame onto a Vulkan one (ENOSYS -> -38).
 *
 * With SWO the picture is tone mapped on the GPU, downloaded, blended with
 * the RGBA subtitle on the CPU and uploaded back for NVENC encoding.  The
 * picture ends up 8 bit SDR (software overlay has no 10 bit alpha mode),
 * everything else stays on the GPU.
 */
static int sw_overlay(void)
{
    const char *d = getenv("FN_SHIM_SWO");
    return d && *d == '1';
}

/* ------------------------------------------------------------------ */
/* small struct accessors                                             */
/* ------------------------------------------------------------------ */
static void *buf_data(void *ref)
{
    return ref ? ((shim_bufref *)ref)->data : NULL;
}

static int avf_fmt(void *f)
{
    return f ? *(int *)((char *)f + AVF_FORMAT) : -1;
}

static void *avf_hwctx(void *f)
{
    return f ? *(void **)((char *)f + AVF_HWCTX) : NULL;
}

static int avf_w(void *f) { return f ? *(int *)((char *)f + AVF_WIDTH) : -1; }
static int avf_h(void *f) { return f ? *(int *)((char *)f + AVF_HEIGHT) : -1; }

static int hwfc_fmt(void *fc)
{
    return fc ? *(int *)((char *)fc + HWFC_FORMAT) : -1;
}

static int hwfc_swfmt(void *fc)
{
    return fc ? *(int *)((char *)fc + HWFC_SWFORMAT) : -1;
}

static void *hwfc_device(void *fc)
{
    return fc ? *(void **)((char *)fc + HWFC_DEVICE) : NULL;
}

static int hwfc_devtype(void *fc)
{
    void *d = hwfc_device(fc);
    return d ? *(int *)((char *)d + HWDC_TYPE) : -1;
}

typedef const char *(*pix_name_t)(int);
static pix_name_t g_pix_name = NULL;

static const char *pixname(int fmt)
{
    if (!g_pix_name) {
        g_pix_name = (pix_name_t)dlsym(RTLD_DEFAULT, "av_get_pix_fmt_name");
        if (!g_pix_name) g_pix_name = (pix_name_t)dlsym(RTLD_NEXT, "av_get_pix_fmt_name");
    }
    if (!g_pix_name) return "?";
    const char *n = g_pix_name(fmt);
    return n ? n : "?";
}

/* the AVPixelFormat enum values are resolved at run time, the shim is built
 * without the FFmpeg headers */
static int g_fmt_cuda = -12345;
static int g_fmt_vulkan = -12345;

static void resolve_pixfmts(void)
{
    if (g_fmt_cuda != -12345) return;
    for (int i = 0; i < 256; i++) {
        const char *n = pixname(i);
        if (!n) continue;
        if (!strcmp(n, "cuda")   && g_fmt_cuda   == -12345) g_fmt_cuda = i;
        if (!strcmp(n, "vulkan") && g_fmt_vulkan == -12345) g_fmt_vulkan = i;
    }
    shim_log("=== pixfmt resolve: cuda=%d vulkan=%d ===\n", g_fmt_cuda, g_fmt_vulkan);
}

static const char *devname(int type)
{
    switch (type) {
    case AV_HWDEVICE_TYPE_CUDA:    return "CUDA";
    case AV_HWDEVICE_TYPE_VULKAN:  return "VULKAN";
    case 3:  return "VAAPI";
    case 8:  return "DRM";
    case 9:  return "OPENCL";
    default: return "OTHER";
    }
}

/* ------------------------------------------------------------------ */
/* mirror FFmpeg's own log output                                      */
/*                                                                     */
/* FFmpeg routes every message through av_vlog(), av_log() is only a */
/* thin varargs wrapper around it - intercept both.                    */
/* ------------------------------------------------------------------ */
#define AV_LOG_WARNING 32

typedef void (*av_log_t)(void *, int, const char *, ...);
typedef void (*av_vlog_t)(void *, int, const char *, va_list);

static int g_fflog_n = 0;

/*
 * Set when FFmpeg announces that the video decoder will run on the Vulkan
 * shader hwaccel (e.g. HEVC 4:4:4 "Rext": "Format vulkan requires hwaccel
 * hevc_vulkan_shader initialisation.").  Such a pipeline is already native
 * Vulkan end-to-end and must not be forced onto CUDA: swapping its frames
 * context to CUDA makes the shader decoder hang (getPlayLink times out after
 * 40 s with "neSend error, errno=-1").
 */
static int g_vk_shader_decode = 0;

static void ff_log_scan(const char *buf)
{
    if (!buf) return;
    if (strstr(buf, "requires hwaccel") && strstr(buf, "vulkan"))
        g_vk_shader_decode = 1;
}

static void ff_log_dump(int level, const char *buf)
{
    const char *lv = level <= 8  ? "VERBOSE" : level <= 16 ? "DEBUG" :
                     level <= 24 ? "INFO"   : level <= 32 ? "WARN"   :
                     level <= 40 ? "ERROR"  : "FATAL";
    ff_log_scan(buf);
    shim_log("FF<%s> %s", lv, buf);
}

void av_vlog(void *avcl, int level, const char *fmt, va_list vl)
{
    static av_vlog_t real = NULL;
    if (!real) real = (av_vlog_t)dlsym(RTLD_NEXT, "av_vlog");
    if (fmt && (level >= AV_LOG_WARNING || g_fflog_n < 40)) {
        char buf[4096];
        va_list ap;
        va_copy(ap, vl);
        int n = vsnprintf(buf, sizeof(buf), fmt, ap);
        va_end(ap);
        if (n >= 0) { ff_log_dump(level, buf); g_fflog_n++; }
    }
    if (real) real(avcl, level, fmt, vl);
}

void av_log(void *avcl, int level, const char *fmt, ...)
{
    static av_log_t real = NULL;
    if (!real) real = (av_log_t)dlsym(RTLD_NEXT, "av_log");

    if (fmt && (level >= AV_LOG_WARNING || g_fflog_n < 40)) {
        char buf[4096];
        va_list ap;
        va_start(ap, fmt);
        int n = vsnprintf(buf, sizeof(buf), fmt, ap);
        va_end(ap);
        if (n >= 0) { ff_log_dump(level, buf); g_fflog_n++; }
    }

    if (real) {
        va_list ap;
        va_start(ap, fmt);
        real(avcl, level, fmt, ap);
        va_end(ap);
    }
}

void av_log_set_level(int level)
{
    static void (*real)(int) = NULL;
    if (!real) real = (void (*)(int))dlsym(RTLD_NEXT, "av_log_set_level");
    if (debug_on()) {
        shim_log("=== av_log_set_level(%d) forced to VERBOSE ===\n", level);
        if (real) real(8);          /* AV_LOG_VERBOSE */
        return;
    }
    if (real) real(level);
}

/* ------------------------------------------------------------------ */
/* hardware device handling                                            */
/* ------------------------------------------------------------------ */
typedef int  (*hwdev_create_t)(void **, int, const char *, void *, int);
typedef int  (*hwdev_derived_t)(void **, int, void *, int);
typedef int  (*hwdev_derived_opts_t)(void **, int, void *, void *, int);
typedef void *(*hwframe_ctx_alloc_t)(void *);
typedef int  (*hwframe_ctx_init_t)(void *);

static void  *g_cuda_dev_ref = NULL;   /* AVBufferRef* of the CUDA device */
static void  *g_cuda_dev_data = NULL;   /* AVHWDeviceContext* of CUDA     */
static void  *g_vk_dev_data = NULL;     /* AVHWDeviceContext* of Vulkan   */

static void remember_device(void *ref, int type)
{
    if (!ref) return;
    if (type == AV_HWDEVICE_TYPE_CUDA) {
        if (!g_cuda_dev_ref) {
            typedef void *(*bref_t)(void *);
            bref_t bref = (bref_t)dlsym(RTLD_DEFAULT, "av_buffer_ref");
            g_cuda_dev_ref = bref ? bref(ref) : ref;
        }
        g_cuda_dev_data = buf_data(ref);
        shim_log("=== device CUDA   data=%p ===\n", g_cuda_dev_data);
    } else if (type == AV_HWDEVICE_TYPE_VULKAN) {
        g_vk_dev_data = buf_data(ref);
        shim_log("=== device VULKAN data=%p ===\n", g_vk_dev_data);
    }
}

int av_hwdevice_ctx_create(void **ref, int type, const char *device, void *opts, int flags)
{
    static hwdev_create_t real = NULL;
    if (!real) real = (hwdev_create_t)dlsym(RTLD_NEXT, "av_hwdevice_ctx_create");
    if (!real) return -1;

    int rc = real(ref, type, device, opts, flags);
    shim_log("=== av_hwdevice_ctx_create type=%d(%s) device='%s' rc=%d ===\n",
             type, devname(type), device ? device : "(null)", rc);
    if (rc == 0) remember_device(*ref, type);
    return rc;
}

int av_hwdevice_ctx_create_derived(void **ref, int type, void *src, int flags)
{
    static hwdev_derived_t real = NULL;
    if (!real) real = (hwdev_derived_t)dlsym(RTLD_NEXT, "av_hwdevice_ctx_create_derived");
    if (!real) return -1;

    int src_type = -1;
    if (src) src_type = *(int *)((char *)src + HWDC_TYPE);

    int rc = real(ref, type, src, flags);
    shim_log("=== av_hwdevice_ctx_create_derived type=%d(%s) src=%s rc=%d ===\n",
             type, devname(type), devname(src_type), rc);
    if (rc == 0) remember_device(*ref, type);
    return rc;
}

int av_hwdevice_ctx_create_derived_opts(void **ref, int type, void *src, void *options, int flags)
{
    static hwdev_derived_opts_t real = NULL;
    if (!real) real = (hwdev_derived_opts_t)dlsym(RTLD_NEXT, "av_hwdevice_ctx_create_derived_opts");
    if (!real) return -1;

    int src_type = -1;
    if (src) src_type = *(int *)((char *)src + HWDC_TYPE);

    int rc = real(ref, type, src, options, flags);
    shim_log("=== av_hwdevice_ctx_create_derived_opts type=%d(%s) src=%s rc=%d ===\n",
             type, devname(type), devname(src_type), rc);
    if (rc == 0) remember_device(*ref, type);
    return rc;
}

/*
 * Allocate the hardware frames context.  When mediasrv asks for the Vulkan
 * frames context we hand out a CUDA one instead, so decoded frames never
 * have to be copied into Vulkan memory.
 */
void *av_hwframe_ctx_alloc(void *device_ctx)
{
    static hwframe_ctx_alloc_t real = NULL;
    if (!real) real = (hwframe_ctx_alloc_t)dlsym(RTLD_NEXT, "av_hwframe_ctx_alloc");
    if (!real) return NULL;

    resolve_pixfmts();
    void *use = device_ctx;

    /*
     * A frames context allocated by libavcodec itself on the Vulkan device
     * belongs to a Vulkan shader hwaccel decoder (e.g. HEVC 4:4:4 "Rext":
     * hevc_vulkan_shader).  That pipeline is native Vulkan and must stay
     * untouched: forcing its frames onto CUDA makes the shader decoder hang
     * (getPlayLink 40 s timeout / "neSend error, errno=-1") and the filter
     * chain would then reject Vulkan frames as well.
     */
    int caller_is_avcodec = 0;
    {
        Dl_info di;
        void *ra = __builtin_return_address(0);
        if (dladdr(ra, &di) && di.dli_fname && strstr(di.dli_fname, "libavcodec"))
            caller_is_avcodec = 1;
    }

    if (device_ctx && g_vk_dev_data && buf_data(device_ctx) == g_vk_dev_data &&
        (g_vk_shader_decode || caller_is_avcodec)) {
        g_vk_shader_decode = 1;
        shim_log("=== frames ctx alloc: Vulkan shader decode, keeping VULKAN device ===\n");
    } else if (dev_swap_enabled() && rewrite_mode() &&
        g_cuda_dev_ref && g_vk_dev_data && device_ctx &&
        buf_data(device_ctx) == g_vk_dev_data) {
        use = g_cuda_dev_ref;
        shim_log("=== frames ctx alloc: VULKAN device -> CUDA device ===\n");
    }
    void *r = real(use);
    if (r && trace_on()) {
        void *fc = buf_data(r);
        shim_log("=== frames ctx alloc done: dev=%s fmt=%s swfmt=%s ===\n",
                 devname(hwfc_devtype(fc)), pixname(hwfc_fmt(fc)), pixname(hwfc_swfmt(fc)));
    }
    return r;
}

/*
 * Init the frames context.  mediasrv asks for AV_PIX_FMT_VULKAN frames; on a
 * CUDA device that is impossible (cuda_get_buffer() always hands out
 * AV_PIX_FMT_CUDA frames), so the format is corrected here.
 */
int av_hwframe_ctx_init(void *ref)
{
    static hwframe_ctx_init_t real = NULL;
    if (!real) real = (hwframe_ctx_init_t)dlsym(RTLD_NEXT, "av_hwframe_ctx_init");
    if (!real) return -1;

    resolve_pixfmts();
    void *fc = buf_data(ref);
    int dt = hwfc_devtype(fc);
    int fmt = hwfc_fmt(fc);

    if (dev_swap_enabled() && rewrite_mode() && dt == AV_HWDEVICE_TYPE_CUDA &&
        fmt != g_fmt_cuda && fmt != -1) {
        int old = fmt;
        *(int *)((char *)fc + HWFC_FORMAT) = g_fmt_cuda;
        shim_log("=== frames ctx format %s -> %s (CUDA device) ===\n",
                 pixname(old), pixname(g_fmt_cuda));
    }

    int rc = real(ref);
    shim_log("=== av_hwframe_ctx_init dev=%s fmt=%s swfmt=%s %dx%d rc=%d ===\n",
             devname(hwfc_devtype(fc)), pixname(hwfc_fmt(fc)),
             pixname(hwfc_swfmt(fc)), *(int *)((char *)fc + HWFC_WIDTH),
             *(int *)((char *)fc + HWFC_HEIGHT), rc);
    return rc;
}

/* ------------------------------------------------------------------ */
/* frame transfer tracing                                              */
/* ------------------------------------------------------------------ */
typedef int (*hwframe_transfer_t)(void *, const void *, int);
typedef int (*hwframe_get_buf_t)(void *, void *);
typedef int (*buffersrc_add_t)(void *, void *, int);

int av_hwframe_transfer_data(void *dst, const void *src, int flags)
{
    static hwframe_transfer_t real = NULL;
    if (!real) real = (hwframe_transfer_t)dlsym(RTLD_NEXT, "av_hwframe_transfer_data");
    if (!real) return -1;

    resolve_pixfmts();
    int dfmt = avf_fmt((void *)dst), sfmt = avf_fmt((void *)src);
    void *dfc = avf_hwctx((void *)dst), *sfc = avf_hwctx((void *)src);

    int rc = real(dst, src, flags);
    if (trace_on())
        shim_log("=== av_hwframe_transfer_data src=%s(->%s) dst=%s(->%s) rc=%d ===\n",
                 pixname(sfmt), pixname(sfc ? hwfc_fmt(sfc) : -1),
                 pixname(dfmt), pixname(dfc ? hwfc_fmt(dfc) : -1), rc);
    return rc;
}

int av_hwframe_get_buffer(void *ref, void *frame)
{
    static hwframe_get_buf_t real = NULL;
    if (!real) real = (hwframe_get_buf_t)dlsym(RTLD_NEXT, "av_hwframe_get_buffer");
    if (!real) return -1;
    int rc = real(ref, frame);
    void *fc = buf_data(ref);
    if (trace_on())
        shim_log("=== av_hwframe_get_buffer dev=%s fmt=%s rc=%d frame_fmt=%s ===\n",
                 devname(hwfc_devtype(fc)), pixname(hwfc_fmt(fc)), rc,
                 pixname(avf_fmt(frame)));
    return rc;
}

int av_buffersrc_add_frame_flags(void *ctx, void *frame, int flags)
{
    static buffersrc_add_t real = NULL;
    if (!real) real = (buffersrc_add_t)dlsym(RTLD_NEXT, "av_buffersrc_add_frame_flags");
    if (!real) return -1;
    int rc = real(ctx, frame, flags);
    if (trace_on())
        shim_log("=== av_buffersrc_add_frame_flags frame_fmt=%s rc=%d ===\n",
                 pixname(avf_fmt(frame)), rc);
    return rc;
}


/* ------------------------------------------------------------------ */
/* frame allocation probes                                              */
/* ------------------------------------------------------------------ */
typedef int (*frame_get_buffer_t)(void *, int);

int av_frame_get_buffer(void *frame, int flags)
{
    static frame_get_buffer_t real = NULL;
    if (!real) real = (frame_get_buffer_t)dlsym(RTLD_NEXT, "av_frame_get_buffer");
    if (!real) return -1;
    int rc = real(frame, flags);
    if (trace_on() || rc < 0)
        shim_log("=== av_frame_get_buffer fmt=%s %dx%d rc=%d ===\n",
                 pixname(avf_fmt(frame)), avf_w(frame), avf_h(frame), rc);
    return rc;
}

/* ------------------------------------------------------------------ */
/* filter graph rewriting                                              */
/* ------------------------------------------------------------------ */
static int starts_with(const char *s, size_t pos, const char *lit)
{
    return strncmp(s + pos, lit, strlen(lit)) == 0;
}

static int all_digits(const char *s, size_t n)
{
    if (n == 0) return 0;
    for (size_t i = 0; i < n; i++)
        if (s[i] < '0' || s[i] > '9') return 0;
    return 1;
}

static void copy_tok(char *dst, size_t cap, const char *src, size_t n)
{
    if (n >= cap) n = cap - 1;
    memcpy(dst, src, n);
    dst[n] = 0;
}

typedef struct {
    int  w;
    int  h;
    int  peak;
    int  has_tonemap;
    char alg[32];
    char f1[32];
    int  has_wm;
    int  wm_x;
    int  wm_y;
    int  wm_repeat;
    char wm_eof[32];
} span_t;

static void parse_scale_opts(const char *s, size_t *i, span_t *sp)
{
    int pos = 0;
    for (;;) {
        size_t ts = *i;
        while (s[*i] && s[*i] != ':' && s[*i] != ',' && s[*i] != '[' && s[*i] != ';') (*i)++;
        size_t tl = *i - ts;
        char tok[192];
        if (tl >= sizeof(tok)) tl = sizeof(tok) - 1;
        memcpy(tok, s + ts, tl);
        tok[tl] = 0;

        if (starts_with(tok, 0, "w="))                sp->w = atoi(tok + 2);
        else if (starts_with(tok, 0, "h="))           sp->h = atoi(tok + 2);
        else if (starts_with(tok, 0, "tonemap=")) {
            copy_tok(sp->alg, sizeof(sp->alg), tok + 8, strlen(tok + 8));
            sp->has_tonemap = 1;
        }
        else if (starts_with(tok, 0, "target_peak=")) sp->peak = atoi(tok + 12);
        else if (starts_with(tok, 0, "peak="))        sp->peak = atoi(tok + 5);
        else if (starts_with(tok, 0, "format="))      copy_tok(sp->f1, sizeof(sp->f1), tok + 7, strlen(tok + 7));
        else if (starts_with(tok, 0, "watermark="))            sp->has_wm = atoi(tok + 10);
        else if (starts_with(tok, 0, "watermark_x="))          sp->wm_x = atoi(tok + 12);
        else if (starts_with(tok, 0, "watermark_y="))          sp->wm_y = atoi(tok + 12);
        else if (starts_with(tok, 0, "watermark_repeatlast=")) sp->wm_repeat = atoi(tok + 21);
        else if (starts_with(tok, 0, "watermark_eof_action=")) copy_tok(sp->wm_eof, sizeof(sp->wm_eof), tok + 21, strlen(tok + 21));
        else if (all_digits(tok, tl)) {
            if (pos == 0)      sp->w = atoi(tok);
            else if (pos == 1) sp->h = atoi(tok);
            pos++;
        }

        if (s[*i] == ':') { (*i)++; continue; }
        break;
    }
}

static const char *map_alg(const char *alg)
{
    static const char *known[] = { "none", "clip", "linear", "gamma",
                                   "reinhard", "hable", "mobius", "bt2390", NULL };
    if (!alg || !*alg) return "bt2390";
    for (int i = 0; known[i]; i++)
        if (strcmp(alg, known[i]) == 0) return alg;
    return "bt2390";
}

static const char *map_fmt(const char *fmt, const char *fallback)
{
    if (!fmt || !*fmt) return fallback;
    if (strcmp(fmt, "p010") == 0)          return "p010le";
    if (strcmp(fmt, "p010le") == 0)        return "p010le";
    if (strcmp(fmt, "yuv420p10le") == 0)   return "yuv420p10le";
    if (strcmp(fmt, "yuv420p") == 0)       return "yuv420p";
    if (strcmp(fmt, "nv12") == 0)          return "nv12";
    if (strcmp(fmt, "p016le") == 0)        return "p016le";
    if (strcmp(fmt, "rgba") == 0)          return "rgba";
    return fallback;
}

/* replace a token inside a buffer without corrupting the remainder */
static int replace_token(char *buf, size_t cap, const char *from, const char *to)
{
    char tmp[4096];
    char *p = strstr(buf, from);
    if (!p) return 0;
    size_t head = (size_t)(p - buf);
    snprintf(tmp, sizeof(tmp), "%.*s%s%s", (int)head, buf, to, p + strlen(from));
    snprintf(buf, cap, "%s", tmp);
    return 1;
}

/*
 * Rewrite a whole filter chain into a pure CUDA one.
 *
 * mediasrv builds two chain shapes for NVIDIA:
 *
 *  a) plain video chain
 *     setparams=...,scale_vulkan=w=W:h=H:transpose=none:tonemap=T:format=F,
 *     hwupload=derive_device=cuda
 *       -> setparams=...,scale_cuda=w=W:h=H:format=p010le,
 *          tonemap_cuda=tonemap=A:peak=P:desat=0:format=F2
 *
 *  b) watermark / bitmap subtitle chain (two inputs, labels)
 *     [0:2]scale=s=..:flags=fast_bilinear,format=rgba,hwupload@vulkan_upload[sub];
 *     [0:0]null[main];
 *     [main][sub]scale_vulkan=w=W:h=H:tonemap=T:format=F:watermark=1:
 *                 watermark_x=X:watermark_y=Y:watermark_eof_action=E:
 *                 watermark_repeatlast=R,hwupload=derive_device=cuda
 *       -> [0:2]scale=s=..:flags=fast_bilinear,format=yuva420p,hwupload_cuda[sub];
 *          [0:0]scale_cuda=w=W:h=H:format=p010le[main];
 *          [main][sub]overlay_cuda=x=X:y=Y:eof_action=E:repeatlast=R,
 *                     tonemap_cuda=tonemap=A:peak=P:desat=0:format=p010le
 *
 * The fnOS fork of scale_vulkan blends the second input as a watermark and
 * tone maps the main picture in one go; overlay_cuda + tonemap_cuda is the
 * closest stock-FFmpeg equivalent.
 */
static char *rewrite_chain(const char *in)
{
    /* --- pass 1: read the options of the scale_vulkan composite --- */
    span_t sp;
    memset(&sp, 0, sizeof(sp));
    int have_sv = 0;
    const char *sv = strstr(in, "scale_vulkan=");
    if (sv) {
        size_t i = (size_t)(sv - in) + strlen("scale_vulkan=");
        parse_scale_opts(in, &i, &sp);
        have_sv = 1;
    }

    int w       = sp.w > 0 ? sp.w : 1920;
    int h       = sp.h > 0 ? sp.h : 1080;
    int peak    = sp.peak > 0 ? sp.peak : 100;
    int wm      = sp.has_wm;
    int wm_x    = sp.wm_x;
    int wm_y    = sp.wm_y;
    int wm_rep  = sp.wm_repeat;
    const char *wm_eof = sp.wm_eof[0] ? sp.wm_eof : "pass";
    const char *alg   = map_alg(sp.alg);
    const char *outfmt = map_fmt(sp.f1, "p010le");

    /*
     * SWO (CPU blended subtitle) output format feeding hwupload_cuda / NVENC.
     *
     * With NV12 and a width that is not a multiple of 32 bytes the last
     * partial row block is lost: a 720 px wide frame loses the rightmost
     * 16 luma columns (and ~8 chroma bytes), which the decoder shows as a
     * bright green vertical bar on the right edge (Y=0, U=V=0).  Planar
     * yuv420p does not have this problem and is accepted by NVENC on CUDA
     * frames just the same, so use it for those widths.
     */
    const char *ovfmt = outfmt;
    if (sw_overlay() && wm && strcmp(outfmt, "nv12") == 0 && (w % 32) != 0)
        ovfmt = "yuv420p";

    size_t cap = strlen(in) * 3 + 8192;
    char *out = malloc(cap);
    if (!out) return NULL;
    out[0] = 0;

    int replaced = 0;
    int swo = sw_overlay();
    char last_sep = ',';

    const char *cur = in;
    while (*cur) {
        const char *stop = cur;
        while (*stop && *stop != ',' && *stop != ';') stop++;
        size_t seg_len = (size_t)(stop - cur);
        char seg[2048];
        if (seg_len >= sizeof(seg)) seg_len = sizeof(seg) - 1;
        memcpy(seg, cur, seg_len);
        seg[seg_len] = 0;
        char sep = *stop;               /* ',' or ';' or '\0' */

        char rep[2048];
        rep[0] = 0;
        int drop = 0;

        if (strstr(seg, "scale_vulkan=")) {
            /* composite filter: keep the input labels in front of it */
            const char *lab = seg;
            const char *body = strstr(seg, "scale_vulkan=");
            size_t lablen = (size_t)(body - seg);
            char labels[256];
            if (lablen >= sizeof(labels)) lablen = sizeof(labels) - 1;
            memcpy(labels, lab, lablen);
            labels[lablen] = 0;

            if (swo && wm) {
                /* CPU blend, then lift back to the *original* output format
                 * (p010le for 10-bit sources, nv12 for 8-bit ones) so the
                 * CUDA frames handed to NVENC match the encoder profile
                 * mediasrv configured (10-bit vs 8-bit). */
                snprintf(rep, sizeof(rep),
                         "%soverlay=x=%d:y=%d,format=%s[ov]",
                         labels, wm_x, wm_y, ovfmt);
            } else if (wm && sp.has_tonemap) {
                snprintf(rep, sizeof(rep),
                         "%soverlay_cuda=x=%d:y=%d:eof_action=%s:repeatlast=%d"
                         ",tonemap_cuda=tonemap=%s:peak=%d:desat=0:format=%s",
                         labels, wm_x, wm_y, wm_eof, wm_rep, alg, peak, outfmt);
            } else if (wm) {
                snprintf(rep, sizeof(rep),
                         "%soverlay_cuda=x=%d:y=%d:eof_action=%s:repeatlast=%d",
                         labels, wm_x, wm_y, wm_eof, wm_rep);
            } else if (sp.has_tonemap) {
                snprintf(rep, sizeof(rep),
                         "%sscale_cuda=w=%d:h=%d:format=p010le"
                         ",tonemap_cuda=tonemap=%s:peak=%d:desat=0:format=%s",
                         labels, w, h, alg, peak, outfmt);
            } else {
                snprintf(rep, sizeof(rep),
                         "%sscale_cuda=w=%d:h=%d:format=%s",
                         labels, w, h, outfmt);
            }
            replaced = 1;
        } else if (strstr(seg, "hwupload=derive_device=cuda") ||
                   strstr(seg, "hwmap=derive_device=vulkan") ||
                   strstr(seg, "hwmap=derive_device=cuda")) {
            drop = 1;                       /* the graph is CUDA already */
        } else if (strstr(seg, "hwupload@vulkan_upload")) {
            snprintf(rep, sizeof(rep), "%s", seg);
            if (wm && swo && strstr(seg, "[sub]")) {
                /* subtitle layer of the watermark chain: keep it in software so
                 * the CPU can blend it; the "[sub]" output label must survive,
                 * hence null instead of dropping the segment */
                replace_token(rep, sizeof(rep), "hwupload@vulkan_upload", "null");
            } else {
                /* Main picture (or any non-SWO upload): mediasrv only emits
                 * this upload when the decoder runs in software (e.g. H.264
                 * High 10 that NVDEC cannot decode), so the frames must be
                 * uploaded to CUDA here, otherwise scale_cuda receives a
                 * software frame and graph config fails with -38.  Hardware
                 * decode chains have no upload on the main branch at all. */
                replace_token(rep, sizeof(rep), "hwupload@vulkan_upload", "hwupload_cuda");
                if (wm) replace_token(rep, sizeof(rep), "format=rgba", "format=yuva420p");
            }
            replaced = 1;
        } else if (wm && strstr(seg, "[main]") && strstr(seg, "null")) {
            /* the main picture producer gets the scale, the composite does
             * the blending and the tone mapping */
            const char *np = strstr(seg, "null");
            size_t pre = (size_t)(np - seg);
            if (swo) {
                if (sp.has_tonemap) {
                    snprintf(rep, sizeof(rep),
                             "%.*sscale_cuda=w=%d:h=%d:format=p010le"
                             ",tonemap_cuda=tonemap=%s:peak=%d:desat=0:format=yuv420p"
                             ",hwdownload,format=yuv420p%s",
                             (int)pre, seg, w, h, alg, peak, strstr(seg, "[main]"));
                } else {
                    snprintf(rep, sizeof(rep),
                             "%.*sscale_cuda=w=%d:h=%d:format=yuv420p"
                             ",hwdownload,format=yuv420p%s",
                             (int)pre, seg, w, h, strstr(seg, "[main]"));
                }
            } else {
                snprintf(rep, sizeof(rep), "%.*sscale_cuda=w=%d:h=%d:format=p010le%s",
                         (int)pre, seg, w, h, strstr(seg, "[main]"));
            }
            replaced = 1;
        } else {
            if (wm && strstr(seg, "format=rgba")) {
                snprintf(rep, sizeof(rep), "%s", seg);
                replace_token(rep, sizeof(rep), "format=rgba", "format=yuva420p");
                replaced = 1;
            }
            if (!rep[0]) snprintf(rep, sizeof(rep), "%s", seg);
        }

        if (drop) {
            shim_log("--- drop: %s ---\n", seg);
        } else {
            size_t l = strlen(out);
            if (l + strlen(rep) + 4 < cap) {
                if (l) {
                    char sp2[2];
                    sp2[0] = last_sep ? last_sep : ',';
                    sp2[1] = 0;
                    strcat(out, sp2);
                }
                strcat(out, rep);
            }
            last_sep = sep ? sep : ',';
        }

        if (!stop || !*stop) break;
        cur = stop + 1;
    }

    if (!replaced) { free(out); return NULL; }

    if (swo && wm) {
        /* hand the blended picture back to the GPU for NVENC encoding */
        size_t l = strlen(out);
        if (l + 32 < cap) strcat(out, ";[ov]hwupload_cuda");
    }
    return out;
}

static void handle_graph(const char *tag, const char *filters, const char **use, char **owned)
{
    *owned = NULL;
    *use = filters;
    resolve_pixfmts();
    if (!filters) return;

    if (g_vk_shader_decode) {
        /* decoder runs on the Vulkan shader hwaccel and its frames are
         * Vulkan frames: the native Vulkan filter chain is the correct one */
        shim_log("--- %s: Vulkan shader decode pipeline, keeping original graph ---\n", tag);
        return;
    }

    int vulkan = (strstr(filters, "scale_vulkan") != NULL) ||
                 (strstr(filters, "derive_device=vulkan") != NULL) ||
                 (strstr(filters, "vulkan_upload") != NULL);

    if (debug_on() || vulkan)
        shim_log("=== %s ORIGINAL ===\n%s\n", tag, filters);

    if (!vulkan) return;

    if (rewrite_mode()) {
        if (keep_labelled() && strchr(filters, '[')) {
            shim_log("--- labelled graph kept as original (FN_SHIM_NOWM) ---\n");
            return;
        }
        char *r = rewrite_chain(filters);
        if (r) {
            shim_log("--- %s REPLACED WITH ---\n%s\n", tag, r);
            *use = r;
            *owned = r;
        } else {
            shim_log("--- %s: nothing rewritten ---\n", tag);
        }
    }
}

/* ------------------------------------------------------------------ */
/* libavfilter entry points                                            */
/* ------------------------------------------------------------------ */
typedef int (*seg_parse_t)(void *, const char *, int, void **);
typedef int (*parse_ptr_t)(void *, const char *, void **, void **, void *);
typedef int (*parse2_t)(void *, const char *, void **, void **);

int avfilter_graph_segment_parse(void *graph, const char *graph_str, int flags, void **seg)
{
    static seg_parse_t real = NULL;
    if (!real) real = (seg_parse_t)dlsym(RTLD_NEXT, "avfilter_graph_segment_parse");
    if (!real) return -1;

    const char *use; char *owned;
    handle_graph("segment_parse", graph_str, &use, &owned);
    int rc = real(graph, use, flags, seg);
    shim_log("=== avfilter_graph_segment_parse rc=%d ===\n", rc);
    free(owned);
    return rc;
}

int avfilter_graph_parse_ptr(void *g, const char *f, void **i, void **o, void *c)
{
    static parse_ptr_t real = NULL;
    if (!real) real = (parse_ptr_t)dlsym(RTLD_NEXT, "avfilter_graph_parse_ptr");
    if (!real) return -1;
    const char *use; char *owned;
    handle_graph("parse_ptr", f, &use, &owned);
    int rc = real(g, use, i, o, c);
    shim_log("=== avfilter_graph_parse_ptr rc=%d ===\n", rc);
    free(owned);
    return rc;
}

int avfilter_graph_parse2(void *g, const char *f, void **i, void **o)
{
    static parse2_t real = NULL;
    if (!real) real = (parse2_t)dlsym(RTLD_NEXT, "avfilter_graph_parse2");
    if (!real) return -1;
    const char *use; char *owned;
    handle_graph("parse2", f, &use, &owned);
    int rc = real(g, use, i, o);
    shim_log("=== avfilter_graph_parse2 rc=%d ===\n", rc);
    free(owned);
    return rc;
}

typedef void *(*alloc_filter_t)(void *, const void *, const char *);
/*
 * avfilter_graph_create_filter() has SEVEN arguments in FFmpeg:
 *   (graph, filter, name, args, opaque, filter_init, filter_priv)
 * Truncating it to four silently corrupts the call: on x86-64 the 5th/6th/7th
 * arguments live in r8/r9/stack, so the callee would read a garbage
 * filter_init callback -> buffersrc creation fails with ENOMEM (-12).
 * filter_init is mandatory for buffer/subtitle sources, so the full
 * signature must be forwarded verbatim.
 */
typedef int (*create_filter_t)(void *, const void *, const char *, const char *, void *,
                               void *(*)(void *), void *);
typedef int (*init_str_t)(void *, const char *);

void *avfilter_graph_alloc_filter(void *graph, const void *filter, const char *name)
{
    static alloc_filter_t real = NULL;
    if (!real) real = (alloc_filter_t)dlsym(RTLD_NEXT, "avfilter_graph_alloc_filter");
    if (!real) return NULL;
    void *r = real(graph, filter, name);
    if (debug_on()) shim_log("=== alloc_filter name='%s' -> %p ===\n", name ? name : "?", r);
    return r;
}

int avfilter_graph_create_filter(void *graph, const void *filter, const char *name,
                                  const char *args, void *opaque,
                                  void *(*filter_init)(void *), void *filter_priv)
{
    static create_filter_t real = NULL;
    if (!real) real = (create_filter_t)dlsym(RTLD_NEXT, "avfilter_graph_create_filter");
    if (!real) return -1;

    if (debug_on())
        shim_log("=== create_filter name='%s' args='%s' ===\n",
                 name ? name : "?", args ? args : "(null)");

    const char *use = args;
    char *owned = NULL;
    if (args && g_vk_shader_decode == 0 &&
        strstr(args, "derive_device=vulkan") && rewrite_mode()) {
        const char *p = strstr(args, "derive_device=vulkan");
        size_t head = (size_t)(p - args);
        size_t tail = strlen(p + strlen("derive_device=vulkan"));
        owned = malloc(head + strlen("derive_device=cuda") + tail + 1);
        if (owned) {
            memcpy(owned, args, head);
            memcpy(owned + head, "derive_device=cuda", strlen("derive_device=cuda"));
            memcpy(owned + head + strlen("derive_device=cuda"),
                   p + strlen("derive_device=vulkan"), tail + 1);
            shim_log("--- create_filter args REPLACED ---\n%s\n", owned);
            use = owned;
        }
    }
    int rc = real(graph, filter, name, use, opaque, filter_init, filter_priv);
    shim_log("=== create_filter '%s' rc=%d ===\n", name ? name : "?", rc);
    free(owned);
    return rc;
}

int avfilter_init_str(void *ctx, const char *args)
{
    static init_str_t real = NULL;
    if (!real) real = (init_str_t)dlsym(RTLD_NEXT, "avfilter_init_str");
    if (!real) return -1;
    if (debug_on() && args) shim_log("=== init_str args='%s' ===\n", args);
    return real(ctx, args);
}
