/* Ponte GL da Entry Evo: o mesmo fluxo de operações da NBT Evo (src/shim/gles.c, ops em glops.h) numa porta virtio-serial
 * (/dev/virtio-ports/idemu.gl) que o QEMU liga ao socket do glhost. Pedido [u32 tamanho][ops], resposta [u32 tamanho][dados]
 * (src/glhost/host.c idle()): o glhost responde a todo pedido, então cada envio espera a resposta. Sem a porta, as operações
 * são descartadas (o HMI segue sem tela). */
#include "../shim/common.h"
extern long read(int, void *, unsigned long);
extern int *__errno_location(void);
volatile int br_lock_v;
static u32 *Q, *P; static u32 qn, pcap; static int fd = -2, dead;
static u32 rlen;
#define QCAP (2 * 1024 * 1024)
void br_init(void)
{
  if (fd != -2) return;
  { extern char *getenv(const char *); const char *d = getenv("IDEMU_GL_DEV"); fd = open(d && *d ? d : "/dev/virtio-ports/idemu.gl", 2 /* O_RDWR */); }
  Q = (u32 *)malloc(QCAP * 4 + 64); pcap = 8 << 20; P = (u32 *)malloc(pcap);
  if (fd < 0) dead = 1;
}
static int wall(const void *b, u32 n)
{
  const u8 *p = (const u8 *)b;
  while (n) { long w = write(fd, p, n); if (w < 0 && *__errno_location() == 4) continue; if (w <= 0) return -1; p += w; n -= (u32)w; }
  return 0;
}
static int rall(void *b, u32 n)
{
  u8 *p = (u8 *)b;
  while (n) { long r = read(fd, p, n); if (r < 0 && *__errno_location() == 4) continue; if (r <= 0) return -1; p += r; n -= (u32)r; }
  return 0;
}
u32 *br_begin(u32 op, u32 n)
{
  if (qn + 2 + n > QCAP - 8) br_flush();
  if (2 + n > QCAP - 8) { static u32 junk[16]; return junk; }   /* maior que a fila: o chamador já divide em pedaços (CHUNK) */
  u32 *p = Q + qn; p[0] = op; p[1] = n; qn += 2 + n; return p + 2;
}
void br_flush(void)
{
  u32 n;
  if (!qn) return;
  n = qn * 4; qn = 0; rlen = 0;
  if (dead) return;
  if (wall(&n, 4) || wall(Q, n) || rall(&rlen, 4)) { dead = 1; rlen = 0; return; }
  if (rlen > pcap) { u32 left = rlen; while (left) { u32 c = left > pcap ? pcap : left; if (rall(P, c)) { dead = 1; break; } left -= c; } rlen = 0; return; }
  if (rlen && rall(P, rlen)) { dead = 1; rlen = 0; }
}
u32 br_sync(u32 **rep)
{
  if (!qn) { u32 *p = br_begin(OP_FINISH, 0); (void)p; }   /* pedido vazio: manda um FINISH para ter a resposta */
  br_flush(); *rep = P;
  return rlen;
}
static void putstr(const char *s, u32 a, u32 b, u32 c)
{
  u32 l = strlen(s); u32 nw = (l + 3) / 4;
  u32 *p = br_begin(OP_LOG, 4 + nw); p[0] = l; p[1] = a; p[2] = b; p[3] = c; memcpy(p + 4, s, l);
}
void br_logx(const char *s, u32 a, u32 b, u32 c) { LOCK(); putstr(s, a, b, c); br_flush(); UNLOCK(); }
void br_log(const char *s) { br_logx(s, 0, 0, 0); }
