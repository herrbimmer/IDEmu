/* SPDX-License-Identifier: GPL-2.0-or-later (part of a QEMU build) */
/*
 * IDEmu CIC: drawing engine of the Fujitsu MB86297 "Carmine". Runs the display lists that the original devg-carmine.so sends, on the host.
 *
 * There is no public command list for this chip. The formats below come from the disassembly of devg-carmine.so 008_090_002 and from recorded
 * lists; register and blend codes follow the older Fujitsu Coral chips and OpenGL order. Only the 2D part of the driver is covered: fills, copies,
 * alpha maps and textured rectangles/triangles with fixed-point vertices. An unknown command ends the list and is logged.
 *
 * Pixels are 32-bit words R<<24 | G<<16 | B<<8 | A as the CPU sees them; colors in register 0x120 are A<<24 | R<<16 | G<<8 | B.
 */
#include "qemu/osdep.h"
#include "qemu/bswap.h"
#include "qemu/error-report.h"
#include "qemu/host-utils.h"
#include <math.h>
#include "cic_carmine.h"

#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC optimize("O3")
#endif

enum { R_MODE = 0x108, R_TEXMODE = 0x10a, R_ROP = 0x10c, R_BLEND = 0x10d, R_FB = 0x110, R_STRIDE = 0x111,
       R_CXMIN = 0x115, R_CXMAX, R_CYMIN, R_CYMAX, R_AMAP = 0x11d, R_MASK = 0x11f, R_FC = 0x120, R_ENV0 = 0xa8, R_ENV1, R_CONST = 0xbc };

typedef struct { int32_t x, y; int32_t s, t; } Vtx;          /* 16.16 */

typedef struct {
    uint8_t *vram;
    uint32_t reg[0x200];
    uint32_t tex_addr, tex_w, tex_h, tex_fmt, tex_filter;
    Vtx v[6];
    int nv, prim;
    Vtx pt[3];                  /* vertices of the flat 2D triangles (0x71/0x07) */
    CarmineDirty dirty;
    void *opaque;
} Carmine;

static Carmine gc;

/* idemu/cic.py looks for this text in the executable: a QEMU without it needs software drawing (CIC_SWDRAW=1) */
__attribute__((used)) static const char engine_tag[] = "cic-carmine-engine=1";

#define VRAM_SIZE 0x8000000u

static inline uint32_t div255(uint32_t v) { v += 128; return (v + (v >> 8)) >> 8; }
static inline uint32_t argb_to_rgba(uint32_t c) { return (c << 8) | (c >> 24); }

static bool in_vram(uint32_t base, uint64_t stride, int y1, uint64_t x1, unsigned bpp)
{
    return base < VRAM_SIZE && (uint64_t)base + stride * y1 * bpp + x1 * bpp <= VRAM_SIZE;
}

/* ------------------------------------------------------------------ blending */
static inline uint32_t factor(unsigned code, uint32_t sc, uint32_t dc, uint32_t sa, uint32_t da)
{
    switch (code) {
    case 0: return 0;
    case 1: return 255;
    case 2: return sc;
    case 3: return 255 - sc;
    case 4: return dc;
    case 5: return 255 - dc;
    case 6: return sa;
    case 7: return 255 - sa;
    case 8: return da;
    case 9: return 255 - da;
    default: return 255;
    }
}

static inline uint32_t blend_px(uint32_t s, uint32_t d, uint32_t mode, uint32_t keep)
{
    unsigned fs = (mode >> 8) & 15, fd = (mode >> 12) & 15;
    uint32_t sa = s & 255, da = d & 255, o = 0;
    for (int sh = 0; sh < 32; sh += 8) {
        uint32_t sc = (s >> sh) & 255, dc = (d >> sh) & 255;
        uint32_t v = div255(sc * factor(fs, sc, dc, sa, da) + dc * factor(fd, sc, dc, sa, da));
        o |= MIN(v, 255u) << sh;
    }
    return (o & ~keep) | (d & keep);
}

/* mask bits 3..0 = R G B A writable */
static inline uint32_t keep_mask(uint32_t m)
{
    return ((m & 8) ? 0 : 0xff000000u) | ((m & 4) ? 0 : 0xff0000u) | ((m & 2) ? 0 : 0xff00u) | ((m & 1) ? 0 : 0xffu);
}

/* source over for the color channels, alpha untouched: almost all of the menu */
static void row_over_rgb(uint32_t *restrict d, const uint32_t *restrict s, int n)
{
    uint8_t *restrict db = (uint8_t *)d;
    const uint8_t *restrict sb = (const uint8_t *)s;
    for (int i = 0; i < n; i++) {
        unsigned a = sb[i * 4], na = 255 - a;
        for (int c = 1; c < 4; c++) {
            unsigned v = sb[i * 4 + c] * a + db[i * 4 + c] * na + 128;
            db[i * 4 + c] = (v + (v >> 8)) >> 8;
        }
    }
}

/* alpha only: a = as + ad * (1 - as) */
static void row_over_alpha(uint32_t *restrict d, const uint32_t *restrict s, int n)
{
    for (int i = 0; i < n; i++) {
        uint32_t sa = s[i] & 255, da = d[i] & 255, v = da * (255 - sa) + 128;
        d[i] = (d[i] & ~255u) | MIN(sa + ((v + (v >> 8)) >> 8), 255u);
    }
}

/* source over with the same factors for alpha: a = as * as + ad * (1 - as) */
static void row_over_all(uint32_t *restrict d, const uint32_t *restrict s, int n)
{
    uint8_t *restrict db = (uint8_t *)d;
    const uint8_t *restrict sb = (const uint8_t *)s;
    for (int i = 0; i < n; i++) {
        unsigned a = sb[i * 4], na = 255 - a;
        for (int c = 0; c < 4; c++) {
            unsigned v = sb[i * 4 + c] * a + db[i * 4 + c] * na + 128;
            db[i * 4 + c] = (v + (v >> 8)) >> 8;
        }
    }
}

static void row_out(uint32_t *restrict d, const uint32_t *restrict s, int n, uint32_t blend, uint32_t mask)
{
    uint32_t keep = keep_mask(mask);
    if (!(blend & 1)) {
        if (!keep) {
            memcpy(d, s, n * 4);
        } else {
            for (int i = 0; i < n; i++) { d[i] = (s[i] & ~keep) | (d[i] & keep); }
        }
    } else if ((blend & 0xff00) == 0x7600 && keep == 0xff) {
        row_over_rgb(d, s, n);
    } else if ((blend & 0xff00) == 0x7600 && !keep) {
        row_over_all(d, s, n);
    } else if ((blend & 0xff00) == 0x7100 && keep == 0xffffff00u) {
        row_over_alpha(d, s, n);
    } else {
        for (int i = 0; i < n; i++) { d[i] = blend_px(s[i], d[i], blend, keep); }
    }
}

/* ------------------------------------------------------------------ targets */
static bool clip_rect(int *x0, int *y0, int *x1, int *y1)           /* x1, y1 exclusive */
{
    *x0 = MAX(*x0, (int)gc.reg[R_CXMIN]); *y0 = MAX(*y0, (int)gc.reg[R_CYMIN]);
    *x1 = MIN(*x1, (int)gc.reg[R_CXMAX] + 1); *y1 = MIN(*y1, (int)gc.reg[R_CYMAX] + 1);
    *x0 = MAX(*x0, 0); *y0 = MAX(*y0, 0);
    return *x0 < *x1 && *y0 < *y1;
}

static unsigned fb_bpp(void)
{
    static const uint8_t n[4] = { 1, 2, 4, 4 };
    return n[(gc.reg[R_MODE] >> 15) & 3];
}

/* textures and alpha maps are only drawn on 32-bit surfaces */
static bool fb_is_32bit(void)
{
    if (fb_bpp() != 4) {
        warn_report_once("carmine: textures on a %u-bit surface are not supported", fb_bpp() * 8);
        return false;
    }
    return true;
}

static void mark(uint32_t base, uint32_t stride, int x0, int y0, int x1, int y1, unsigned bpp)
{
    uint32_t a = base + (y0 * stride + x0) * bpp, e = base + ((y1 - 1) * stride + x1) * bpp;
    gc.dirty(gc.opaque, a, e - a);
}

static uint32_t rop(unsigned op, uint32_t s, uint32_t d)
{
    switch (op & 15) {
    case 0: return 0;
    case 1: return s & d;
    case 2: return s & ~d;
    case 3: return s;
    case 4: return ~s & d;
    case 5: return d;
    case 6: return s ^ d;
    case 7: return s | d;
    case 8: return ~(s | d);
    case 9: return ~(s ^ d);
    case 10: return ~d;
    case 11: return s | ~d;
    case 12: return ~s;
    case 13: return ~s | d;
    case 14: return ~(s & d);
    default: return ~0u;
    }
}

static void fill_rect(int x, int y, int w, int h)
{
    int x1 = x + w, y1 = y + h;
    unsigned bpp = fb_bpp();
    uint32_t base = gc.reg[R_FB], stride = gc.reg[R_STRIDE], r = gc.reg[R_ROP];
    if (!clip_rect(&x, &y, &x1, &y1) || !in_vram(base, stride, y1 - 1, x1, bpp)) {
        return;
    }
    uint32_t c = bpp == 4 ? argb_to_rgba(gc.reg[R_FC]) : gc.reg[R_FC];
    uint32_t keep = bpp == 4 ? keep_mask(gc.reg[R_MASK]) : 0;
    bool logic = (r & 0x180) == 0x100;
    for (int j = y; j < y1; j++) {
        uint8_t *p = gc.vram + base + (size_t)j * stride * bpp;
        if (bpp == 4) {
            uint32_t *d = (uint32_t *)p;
            if (!logic && !keep) {
                for (int i = x; i < x1; i++) { d[i] = c; }
            } else {
                for (int i = x; i < x1; i++) { d[i] = ((logic ? rop(r >> 9, c, d[i]) : c) & ~keep) | (d[i] & keep); }
            }
        } else if (bpp == 2) {
            uint16_t *d = (uint16_t *)p;
            for (int i = x; i < x1; i++) { d[i] = logic ? rop(r >> 9, c, d[i]) : c; }
        } else {
            for (int i = x; i < x1; i++) { p[i] = logic ? rop(r >> 9, c, p[i]) : c; }
        }
    }
    mark(base, stride, x, y, x1, y1, bpp);
}

/* source base, stride, y:x, destination base, stride, y:x, h:w */
static void blit_copy(const uint32_t *a)
{
    unsigned bpp = fb_bpp();
    int sx = (int16_t)a[2], sy = (int32_t)a[2] >> 16, dx = (int16_t)a[5], dy = (int32_t)a[5] >> 16, w = a[6] & 0xffff, h = a[6] >> 16;
    if (sx < 0 || sy < 0 || dx < 0 || dy < 0 || !w || !h || !in_vram(a[0], a[1], sy + h - 1, sx + w, bpp) ||
        !in_vram(a[3], a[4], dy + h - 1, dx + w, bpp)) {
        return;
    }
    uint32_t keep = bpp == 4 ? keep_mask(gc.reg[R_MASK]) : 0;
    bool up = a[0] == a[3] && dy > sy;
    for (int k = 0; k < h; k++) {
        int j = up ? h - 1 - k : k;
        const uint8_t *s = gc.vram + a[0] + ((size_t)(sy + j) * a[1] + sx) * bpp;
        uint8_t *d = gc.vram + a[3] + ((size_t)(dy + j) * a[4] + dx) * bpp;
        if (!keep) {
            memmove(d, s, (size_t)w * bpp);
        } else {
            row_out((uint32_t *)d, (const uint32_t *)s, w, 0, gc.reg[R_MASK]);
        }
    }
    mark(a[3], a[4], dx, dy, dx + w, dy + h, bpp);
}

/* source base, stride, y:x, alpha map stride (bytes), y:x in the map, destination y:x, h:w. Map base = register 0x11d */
static void blit_alpha_map(const uint32_t *a)
{
    int sx = (int16_t)a[2], sy = (int32_t)a[2] >> 16, mx = (int16_t)a[4], my = (int32_t)a[4] >> 16;
    int ox = (int16_t)a[5], oy = (int32_t)a[5] >> 16, x = ox, y = oy, x1 = x + (a[6] & 0xffff), y1 = y + (a[6] >> 16);
    uint32_t base = gc.reg[R_FB], stride = gc.reg[R_STRIDE];
    uint32_t line[4096];
    if (!fb_is_32bit() || !clip_rect(&x, &y, &x1, &y1) || x1 - x > 4096 || !in_vram(base, stride, y1 - 1, x1, 4)) {
        return;
    }
    sx += x - ox; mx += x - ox; sy += y - oy; my += y - oy;
    int n = x1 - x, h = y1 - y;
    if (sx < 0 || sy < 0 || mx < 0 || my < 0 || !in_vram(a[0], a[1], sy + h - 1, sx + n, 4) || !in_vram(gc.reg[R_AMAP], a[3], my + h - 1, mx + n, 1)) {
        return;
    }
    for (int j = 0; j < h; j++) {
        const uint32_t *s = (const uint32_t *)(gc.vram + a[0]) + (size_t)(sy + j) * a[1] + sx;
        const uint8_t *m = gc.vram + gc.reg[R_AMAP] + (size_t)(my + j) * a[3] + mx;
        for (int i = 0; i < n; i++) { line[i] = (s[i] & ~255u) | m[i]; }
        row_out((uint32_t *)(gc.vram + base) + (size_t)(y + j) * stride + x, line, n, gc.reg[R_BLEND], gc.reg[R_MASK]);
    }
    mark(base, stride, x, y, x1, y1, 4);
}

/* ------------------------------------------------------------------ textures */
static inline uint32_t texel(int u, int v)
{
    u &= gc.tex_w - 1; v &= gc.tex_h - 1;
    uint32_t i = (uint32_t)v * gc.tex_w + u;
    if (gc.tex_fmt == 0) {
        uint32_t a = gc.tex_addr + i;
        return a < VRAM_SIZE ? 0xffffff00u | gc.vram[a] : 0;
    }
    uint32_t a = gc.tex_addr + i * 4;
    return a < VRAM_SIZE ? *(const uint32_t *)(gc.vram + a) : 0;
}

/* texture environment: color from the texture or the constant, alpha = texture [* constant] */
static void env_row(uint32_t *restrict p, int n)
{
    uint32_t e = gc.reg[R_ENV0], k = gc.reg[R_CONST], ka = k & 255;
    if (!(e & 0x0f00)) {                    /* 0x40?0: constant color */
        uint32_t rgb = k & ~255u;
        for (int i = 0; i < n; i++) { p[i] = rgb | (p[i] & 255); }
    }
    if (e & 0x0010) {                       /* 0x4?10: constant alpha */
        for (int i = 0; i < n; i++) {
            uint32_t v = (p[i] & 255) * ka + 128;
            p[i] = (p[i] & ~255u) | ((v + (v >> 8)) >> 8);
        }
    }
}

/* axis-aligned rectangle a (top left) - c (bottom right), texture coordinates 16.16 with 1.0 = whole texture */
static void tex_rect(const Vtx *a, const Vtx *c)
{
    int x = a->x >> 16, y = a->y >> 16, x1 = c->x >> 16, y1 = c->y >> 16, ox = x, oy = y, w = x1 - x, h = y1 - y;
    uint32_t base = gc.reg[R_FB], stride = gc.reg[R_STRIDE], line[4096];
    if (w <= 0 || h <= 0 || !fb_is_32bit() || !clip_rect(&x, &y, &x1, &y1) || x1 - x > 4096 || !in_vram(base, stride, y1 - 1, x1, 4)) {
        return;
    }
    int n = x1 - x;
    /* texel steps in 16.16; the sample is taken in the center of the pixel */
    int64_t du = (int64_t)(c->s - a->s) * gc.tex_w / w, dv = (int64_t)(c->t - a->t) * gc.tex_h / h;
    int64_t u0 = (int64_t)a->s * gc.tex_w + du * (x - ox) + du / 2, v0 = (int64_t)a->t * gc.tex_h + dv * (y - oy) + dv / 2;
    bool exact = du == 65536 && dv == 65536;
    for (int j = 0; j < y1 - y; j++) {
        int64_t v = v0 + dv * j;
        int u = u0 >> 16, tv = (v >> 16) & (gc.tex_h - 1);
        if (exact && u >= 0 && u + n <= (int)gc.tex_w) {
            uint64_t o = gc.tex_addr + ((uint64_t)tv * gc.tex_w + u) * (gc.tex_fmt ? 4 : 1);
            if (o + (uint64_t)n * 4 > VRAM_SIZE) { continue; }
            if (gc.tex_fmt) {
                memcpy(line, gc.vram + o, n * 4);
            } else {
                const uint8_t *m = gc.vram + o;
                for (int i = 0; i < n; i++) { line[i] = 0xffffff00u | m[i]; }
            }
        } else {
            for (int i = 0; i < n; i++) { line[i] = texel((u0 + du * i) >> 16, tv); }
        }
        env_row(line, n);
        row_out((uint32_t *)(gc.vram + base) + (size_t)(y + j) * stride + x, line, n, gc.reg[R_BLEND], gc.reg[R_MASK]);
    }
    mark(base, stride, x, y, x1, y1, 4);
}

/* any triangle; flat = color of register 0x120 instead of the texture */
static void triangle(const Vtx *a, const Vtx *b, const Vtx *c, bool flat)
{
    double ax = a->x / 65536.0, ay = a->y / 65536.0, bx = b->x / 65536.0, by = b->y / 65536.0, cx = c->x / 65536.0, cy = c->y / 65536.0;
    double area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay);
    int x = floor(MIN(ax, MIN(bx, cx))), y = floor(MIN(ay, MIN(by, cy))), x1 = ceil(MAX(ax, MAX(bx, cx))), y1 = ceil(MAX(ay, MAX(by, cy)));
    uint32_t base = gc.reg[R_FB], stride = gc.reg[R_STRIDE], line[4096];
    if (area == 0 || !fb_is_32bit() || !clip_rect(&x, &y, &x1, &y1) || x1 - x > 4096 || !in_vram(base, stride, y1 - 1, x1, 4)) {
        return;
    }
    for (int j = y; j < y1; j++) {
        double py = j + 0.5;
        int first = -1, last = -1;
        for (int i = x; i < x1; i++) {
            double px = i + 0.5;
            double wb = ((px - ax) * (cy - ay) - (cx - ax) * (py - ay)) / area, wc = ((bx - ax) * (py - ay) - (px - ax) * (by - ay)) / area, wa = 1 - wb - wc;
            /* an edge shared by two triangles must be drawn once: the far side of each edge is open */
            if (wa < 0 || wb < 0 || wc <= 0) {
                if (first >= 0) { break; }
                continue;
            }
            if (first < 0) { first = i; }
            last = i;
            line[i - first] = flat ? argb_to_rgba(gc.reg[R_FC]) : texel(floor((wa * a->s + wb * b->s + wc * c->s) / 65536.0 * gc.tex_w),
                                                                       floor((wa * a->t + wb * b->t + wc * c->t) / 65536.0 * gc.tex_h));
        }
        if (first >= 0) {
            if (!flat) { env_row(line, last - first + 1); }
            row_out((uint32_t *)(gc.vram + base) + (size_t)j * stride + first, line, last - first + 1,
                    flat ? 0 : gc.reg[R_BLEND], gc.reg[R_MASK]);
        }
    }
    mark(base, stride, x, y, x1, y1, 4);
}

static void vertex(const uint32_t *w)
{
    gc.v[gc.nv++] = (Vtx){ w[0], w[1], w[2], w[3] };
    if (gc.nv < 6) {
        return;
    }
    gc.nv = 0;
    const Vtx *v = gc.v;
    bool rect = v[0].y == v[1].y && v[1].x == v[2].x && v[0].x == v[4].x && v[4].y == v[2].y && !memcmp(&v[0], &v[3], sizeof(Vtx)) &&
                !memcmp(&v[2], &v[5], sizeof(Vtx)) && v[1].s == v[2].s && v[0].t == v[1].t && v[2].x > v[0].x && v[2].y > v[0].y;
    if (rect) {
        tex_rect(&v[0], &v[2]);
    } else {
        triangle(&v[0], &v[1], &v[2], false);
        triangle(&v[3], &v[4], &v[5], false);
    }
}

/* ------------------------------------------------------------------ display lists */
static int arg_count(uint32_t h)
{
    switch (h >> 24) {
    case 0xf1: return (h >> 16) & 255;                     /* set registers */
    case 0x19: return ((h >> 16) & 255) == 0 ? 3 : 2;      /* texture image / parameters */
    case 0x30: return 4;                                   /* vertex x, y, s, t */
    case 0x09: return 2;                                   /* fill rectangle */
    case 0x0f: return 7;                                   /* copy */
    case 0x1f: return 7;                                   /* blend with an alpha map */
    case 0x71: case 0x07: return 1;                        /* flat triangles */
    case 0x43: return 16;                                  /* matrix */
    case 0x41: case 0x44: return 4;                        /* viewport, view volume */
    case 0x42: case 0x45: case 0x18: return 2;
    case 0x46: case 0xc1: return 1;
    case 0x1a: case 0x20: case 0x21: case 0x23: case 0x40: case 0x64: case 0x68: case 0xdd: case 0xf0: return 0;
    default: return -1;
    }
}

bool carmine_exec(uint8_t *vram, const uint32_t *list, uint32_t count, CarmineDirty dirty, void *opaque)
{
    bool irq = false;
    uint32_t w[17];
    gc.vram = vram; gc.dirty = dirty; gc.opaque = opaque;
    const uint8_t *l = (const uint8_t *)list;
    for (uint32_t i = 0; i < count;) {
        uint32_t h = ldl_le_p(l + i * 4);
        int n = arg_count(h);
        if (n < 0 || i + 1 + n > count) {
            warn_report_once("carmine: command %08x at %u of %u is not known, the rest of the list is skipped", h, i, count);
            return true;
        }
        if (h >> 24 == 0xf1) {
            for (int k = 0; k < n; k++) {
                uint32_t r = (h & 0xffff) + k;
                if (r < ARRAY_SIZE(gc.reg)) { gc.reg[r] = ldl_le_p(l + (i + 1 + k) * 4); }
            }
            i += 1 + n;
            continue;
        }
        for (int k = 0; k < n; k++) { w[k] = ldl_le_p(l + (i + 1 + k) * 4); }
        i += 1 + n;
        switch (h >> 24) {
        case 0x09: fill_rect((int16_t)w[0], (int32_t)w[0] >> 16, w[1] & 0xffff, w[1] >> 16); break;
        case 0x0f: blit_copy(w); break;
        case 0x1f: blit_alpha_map(w); break;
        case 0x19:
            if (n == 3) {
                gc.tex_addr = w[0]; gc.tex_w = w[1] & 0xffff; gc.tex_h = w[1] >> 16; gc.tex_fmt = w[2];
            } else {
                gc.tex_filter = w[0];
            }
            break;
        case 0x21: gc.nv = 0; gc.prim = (h >> 16) & 255; break;
        case 0x30:
            if (gc.prim != 0x13 || (gc.tex_fmt && gc.tex_fmt != 0x50002)) {
                warn_report_once("carmine: primitive %x with texture format %x is not known", gc.prim, gc.tex_fmt);
            } else if (gc.tex_w && gc.tex_h && is_power_of_2(gc.tex_w) && is_power_of_2(gc.tex_h)) { vertex(w); }
            break;
        case 0x71:
            if ((h & 0xffff) < 3) { gc.pt[h & 0xffff] = (Vtx){ (int32_t)(int16_t)w[0] * 65536, ((int32_t)w[0] >> 16) * 65536, 0, 0 }; }
            break;
        case 0x07:
            if ((h & 0xffff) < 3) {
                gc.pt[h & 0xffff] = (Vtx){ (int32_t)(int16_t)w[0] * 65536, ((int32_t)w[0] >> 16) * 65536, 0, 0 };
                triangle(&gc.pt[0], &gc.pt[1], &gc.pt[2], true);
            }
            break;
        case 0xdd: irq = true; break;
        }
    }
    return irq;
}
