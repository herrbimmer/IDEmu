/* pclhook.c - LD_PRELOAD into HmiMain3D (Entry Evo / EntryNav2, IDEmu): pclKeyReadData answers from files, and every key the HMI
 * asks for is logged. GENIVI persistence client library:
 *   int pclKeyReadData(unsigned ldbid, const char *resource_id, unsigned user_no, unsigned seat_no, unsigned char *buf, int size)
 * A file /opt/idemu/pcl/<ldbid>/<resource_id> answers that key (as many bytes as the file has, at most size); otherwise the real
 * library is asked. Log: /tmp/pclhook.log (key, size asked, what was answered). Also pclKeyGetSize for the same files.
 * Freestanding armhf, no headers (built like clusterhud's build_entrynav2.sh). */
typedef unsigned int u32;
typedef unsigned long size_t;
extern void *dlsym(void *, const char *);
extern int open(const char *, int, ...);
extern long read(int, void *, unsigned long);
extern long write(int, const void *, unsigned long);
extern int close(int);
extern int snprintf(char *, unsigned long, const char *, ...);
#define RTLD_NEXT ((void *)-1l)
#define O_RDONLY 0
#define O_WRONLY 1
#define O_CREAT 0x40
#define O_APPEND 0x400

static int (*real_read)(u32, const char *, u32, u32, unsigned char *, int);
static int (*real_size)(u32, const char *, u32, u32);

static void say(const char *key, u32 ldbid, int size, int got, const char *from)
{
  char b[400];
  int n = snprintf(b, sizeof b, "%u %s size %d -> %d %s\n", ldbid, key, size, got, from);
  int fd = open("/tmp/pclhook.log", O_WRONLY | O_CREAT | O_APPEND, 0666);
  if (fd >= 0) {
    if (n > 0) write(fd, b, (unsigned long)(n < (int)sizeof b ? n : (int)sizeof b - 1));
    close(fd);
  }
}

static int from_file(u32 ldbid, const char *key, unsigned char *buf, int size)
{
  char p[300];
  int fd, got = 0;
  long r;
  snprintf(p, sizeof p, "/opt/idemu/pcl/%u/%s", ldbid, key);
  fd = open(p, O_RDONLY);
  if (fd < 0) return -1;
  while (got < size && (r = read(fd, buf + got, (unsigned long)(size - got))) > 0) got += (int)r;
  close(fd);
  return got;
}

int pclKeyReadData(u32 ldbid, const char *key, u32 user, u32 seat, unsigned char *buf, int size)
{
  int got = key ? from_file(ldbid, key, buf, size) : -1;
  if (got >= 0) {
    say(key, ldbid, size, got, "file");
    return got;
  }
  if (!real_read) *(void **)&real_read = dlsym(RTLD_NEXT, "pclKeyReadData");
  got = real_read ? real_read(ldbid, key, user, seat, buf, size) : -1;
  say(key ? key : "(null)", ldbid, size, got, "pcl");
  return got;
}

int pclKeyGetSize(u32 ldbid, const char *key, u32 user, u32 seat)
{
  static unsigned char big[65536];
  int got = key ? from_file(ldbid, key, big, (int)sizeof big) : -1;
  if (got >= 0) return got;
  if (!real_size) *(void **)&real_size = dlsym(RTLD_NEXT, "pclKeyGetSize");
  return real_size ? real_size(ldbid, key, user, seat) : -1;
}
