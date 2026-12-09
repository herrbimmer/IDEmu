/* EGL e wl_egl_window da Entry Evo no IDEmu (o HmiMain3D usa eglBindAPI, eglChooseConfig, eglCreateContext, eglCreateWindowSurface,
 * eglGetDisplay, eglGetError, eglGetProcAddress, eglInitialize, eglMakeCurrent, eglSwapBuffers, eglSwapInterval e, do libpvr_wlegl,
 * wl_egl_window_create/destroy). Um contexto só no glhost: os contextos do guest são nomes. eglSwapBuffers manda OP_SWAP com o
 * tamanho da janela; o glhost apresenta o quadro (logs/renderer.log, frame.rgb). */
#include "../shim/common.h"
extern const struct { const char *n; void *p; } gl_funcs[];
typedef struct { int w, h, dx, dy, aw, ah; void *surface; } wl_egl_window;
typedef struct { u32 magic; wl_egl_window *win; int w, h; } esurf;
extern void glFinish(void);
static void L(const char *s, u32 a, u32 b, u32 c) { br_logx(s, a, b, c); }
static u32 last_err = 0x3000;

wl_egl_window *wl_egl_window_create(void *surface, int w, int h)
{
  wl_egl_window *e = (wl_egl_window *)calloc(1, sizeof *e); e->w = w; e->h = h; e->surface = surface;
  L("wl_egl_window_create", (u32)surface, w, h); return e;
}
void wl_egl_window_destroy(wl_egl_window *e) { L("wl_egl_window_destroy", (u32)e, 0, 0); free(e); }
void wl_egl_window_resize(wl_egl_window *e, int w, int h, int dx, int dy) { if (!e) return; e->w = w; e->h = h; e->dx = dx; e->dy = dy; L("wl_egl_window_resize", w, h, 0); }
void wl_egl_window_get_attached_size(wl_egl_window *e, int *w, int *h) { if (w) *w = e ? e->w : 0; if (h) *h = e ? e->h : 0; }

void *eglGetDisplay(void *n) { L("eglGetDisplay", (u32)n, 0, 0); return (void *)1; }
u32 eglInitialize(void *d, s32 *maj, s32 *min) { L("eglInitialize", 0, 0, 0); if (maj) *maj = 1; if (min) *min = 4; return 1; }
u32 eglTerminate(void *d) { return 1; }
u32 eglBindAPI(u32 api) { L("eglBindAPI", api, 0, 0); return 1; }
u32 eglQueryAPI(void) { return 0x30A0; }
u32 eglChooseConfig(void *d, const s32 *attr, void **cfgs, s32 sz, s32 *num)
{
  u32 i; L("eglChooseConfig", 0, 0, 0);
  if (attr) for (i = 0; attr[i] != 0x3038 && i < 64; i += 2) L(" attr", attr[i], attr[i + 1], 0);
  if (cfgs && sz > 0) cfgs[0] = (void *)1;
  if (num) *num = 1;
  return 1;
}
u32 eglGetConfigs(void *d, void **cfgs, s32 sz, s32 *num) { if (cfgs && sz > 0) cfgs[0] = (void *)1; if (num) *num = 1; return 1; }
u32 eglGetConfigAttrib(void *d, void *cfg, s32 a, s32 *v)
{
  s32 r = 0;
  switch (a) {
  case 0x3020: r = 32; break;                                         /* BUFFER_SIZE */
  case 0x3021: case 0x3022: case 0x3023: case 0x3024: r = 8; break;  /* ALPHA BLUE GREEN RED */
  case 0x3025: r = 24; break; case 0x3026: r = 8; break;             /* DEPTH STENCIL */
  case 0x3028: r = 1; break; case 0x3033: r = 4 | 1; break;          /* CONFIG_ID, SURFACE_TYPE window|pbuffer */
  case 0x3040: r = 4; break; case 0x3042: r = 4; break;              /* RENDERABLE_TYPE ES2, CONFORMANT */
  case 0x302E: r = 1; break;                                         /* NATIVE_VISUAL_ID */
  }
  if (v) *v = r; return 1;
}
static u32 ctx_ctr = 0x100;
void *eglCreateContext(void *d, void *c, void *share, const s32 *attr)
{
  u32 id = ++ctx_ctr; L("eglCreateContext", id, (u32)share, attr ? (u32)attr[1] : 0); return (void *)id;
}
u32 eglDestroyContext(void *d, void *c) { return 1; }
void *eglCreateWindowSurface(void *d, void *c, void *win, const s32 *attr)
{
  esurf *s = (esurf *)calloc(1, sizeof *s); s->magic = 0x45535246; s->win = (wl_egl_window *)win;
  if (s->win) { s->w = s->win->w; s->h = s->win->h; }
  L("eglCreateWindowSurface", (u32)win, s->w, s->h); return s;
}
void *eglCreatePbufferSurface(void *d, void *c, const s32 *attr)
{
  esurf *s = (esurf *)calloc(1, sizeof *s); u32 i; s->magic = 0x45535246; s->w = s->h = 1;
  if (attr) for (i = 0; attr[i] != 0x3038 && i < 64; i += 2) { if (attr[i] == 0x3057) s->w = attr[i + 1]; if (attr[i] == 0x3056) s->h = attr[i + 1]; }
  L("eglCreatePbufferSurface", s->w, s->h, 0); return s;
}
u32 eglDestroySurface(void *d, void *s) { return 1; }
u32 eglQuerySurface(void *d, void *sf, s32 a, s32 *v)
{
  esurf *s = (esurf *)sf; s32 w = s ? (s->win ? s->win->w : s->w) : 0, h = s ? (s->win ? s->win->h : s->h) : 0;
  if (v) *v = a == 0x3057 ? w : a == 0x3056 ? h : 0; return 1;
}
static void *cur_ctx, *cur_draw;      /* um contexto corrente por processo (o glhost tem um só) */
u32 eglMakeCurrent(void *d, void *dr, void *rd, void *ctx)
{
  u32 *p;
  cur_ctx = ctx; cur_draw = dr;
  LOCK(); p = br_begin(OP_SETCTX, 1); p[0] = (u32)ctx; UNLOCK();
  { static int n; if (n++ < 8) L("eglMakeCurrent", (u32)dr, (u32)ctx, 0); }
  return 1;
}
void *eglGetCurrentContext(void) { return cur_ctx; }
void *eglGetCurrentSurface(s32 w) { return cur_draw; }
void *eglGetCurrentDisplay(void) { return (void *)1; }
u32 eglSwapInterval(void *d, s32 i) { return 1; }
u32 eglGetError(void) { u32 e = last_err; last_err = 0x3000; return e; }
u32 eglWaitClient(void) { glFinish(); return 1; }
u32 eglWaitGL(void) { glFinish(); return 1; }
u32 eglWaitNative(s32 e) { return 1; }
u32 eglReleaseThread(void) { return 1; }
const char *eglQueryString(void *d, s32 n)
{
  switch (n) { case 0x3053: return "Imagination Technologies"; case 0x3054: return "1.4 build 1.9.6.0"; case 0x308D: return "OpenGL_ES";
  case 0x3055: return "EGL_KHR_image EGL_KHR_image_base EGL_WL_bind_wayland_display"; }
  return "";
}
static u32 nswap;
u32 eglSwapBuffers(void *d, void *sf)
{
  esurf *s = (esurf *)sf; u32 *p, *rep; s32 w = 1280, h = 480;
  if (s && s->magic == 0x45535246) { w = s->win ? s->win->w : s->w; h = s->win ? s->win->h : s->h; }
  LOCK(); p = br_begin(OP_SWAP, 2); p[0] = w; p[1] = h; br_sync(&rep); UNLOCK();
  if (++nswap < 5 || nswap % 500 == 0) L("eglSwapBuffers", nswap, w, h);
  return 1;
}
/* extensões: imagens EGL (vídeo) sem conteúdo */
static void *egl_create_image(void *d, void *c, u32 tgt, void *buf, const s32 *attr) { L("eglCreateImageKHR", tgt, (u32)buf, 0); return buf ? buf : (void *)1; }
static u32 egl_destroy_image(void *d, void *img) { return 1; }
static void gl_egl_image_target(u32 tgt, void *img) { L("glEGLImageTargetTexture2DOES", tgt, (u32)img, 0); }
static u32 egl_bind_wl(void *d, void *wd) { return 1; }
static int streq(const char *a, const char *b) { return strcmp(a, b) == 0; }
void *eglGetProcAddress(const char *name)
{
  u32 i;
  if (streq(name, "eglCreateImageKHR")) return (void *)egl_create_image;
  if (streq(name, "eglDestroyImageKHR")) return (void *)egl_destroy_image;
  if (streq(name, "glEGLImageTargetTexture2DOES")) return (void *)gl_egl_image_target;
  if (streq(name, "eglBindWaylandDisplayWL") || streq(name, "eglUnbindWaylandDisplayWL")) return (void *)egl_bind_wl;
  for (i = 0; gl_funcs[i].n; i++) if (streq(gl_funcs[i].n, name)) return gl_funcs[i].p;
  br_log("eglGetProcAddress: sem"); br_log(name);
  return 0;
}
