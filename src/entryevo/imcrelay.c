/* Stand-in for ipcvmost: serves vmostd's two IMC Unix sockets and relays each byte stream over TCP to the host
   (QEMU guestfwd 10.0.2.100:5701/5702 -> the IDEmu virtual IPU, idemu/entryevo.py IpuLink). Freestanding ARM EABI, raw syscalls. */
typedef unsigned int u32; typedef unsigned short u16; typedef unsigned char u8;
static long sc(long n,long a,long b,long c,long d,long e,long f){
  register long r0 asm("r0")=a; register long r1 asm("r1")=b; register long r2 asm("r2")=c;
  register long r3 asm("r3")=d; register long r4 asm("r4")=e; register long r5 asm("r5")=f; register long r7 asm("r7")=n;
  asm volatile("svc 0":"+r"(r0):"r"(r1),"r"(r2),"r"(r3),"r"(r4),"r"(r5),"r"(r7):"memory"); return r0; }
#define S3(n,a,b,c) sc(n,(long)(a),(long)(b),(long)(c),0,0,0)
enum{NR_exit=1,NR_read=3,NR_write=4,NR_close=6,NR_unlink=10,NR_nanosleep=162,NR_poll=168,NR_socket=281,NR_bind=282,
     NR_connect=283,NR_listen=284,NR_accept=285,NR_sendto=290};
static int slen(const char*s){int n=0;while(s[n])n++;return n;}
static void say(const char*s){S3(NR_write,2,s,slen(s));}
static void zsleep(int ms){long ts[2]={ms/1000,(ms%1000)*1000000L};S3(NR_nanosleep,ts,0,0);}
struct sun{u16 fam;char path[108];};
struct sin{u16 fam;u16 port;u32 addr;u8 z[8];};
struct pfd{int fd;short ev,rev;};
static void cpy(char*d,const char*s){while((*d++=*s++));}
static int ulisten(const char*p){struct sun a={1};cpy(a.path,p);S3(NR_unlink,p,0,0);
  int s=S3(NR_socket,1,1,0); if(s<0||S3(NR_bind,s,&a,sizeof a)<0||S3(NR_listen,s,4,0)<0){say("imcrelay: listen failed\n");return -1;}return s;}
static int tconn(int port){for(;;){int s=S3(NR_socket,2,1,0);
  struct sin a={2,(u16)((port>>8)|((port&255)<<8)),0x6402000a};   /* 10.0.2.100: guestfwd do QEMU para o IPU virtual do IDEmu */
  if(S3(NR_connect,s,&a,sizeof a)==0)return s; S3(NR_close,s,0,0); zsleep(500);}}
static void notify(char**envp,const char*msg){for(;*envp;envp++){const char*e=*envp,*k="NOTIFY_SOCKET=";int i=0;
  while(k[i]&&e[i]==k[i])i++; if(k[i])continue; e+=i; struct sun a={1}; int n=slen(e); cpy(a.path,e); if(a.path[0]=='@')a.path[0]=0;
  int s=S3(NR_socket,1,2,0); sc(NR_sendto,s,(long)msg,slen(msg),0,(long)&a,2+n); S3(NR_close,s,0,0);}}
static char buf[65536];
static int pump(int from,int to){int n=S3(NR_read,from,buf,sizeof buf); if(n<=0)return -1;
  for(int o=0;o<n;){int w=S3(NR_write,to,buf+o,n-o); if(w<=0)return -1; o+=w;} return 0;}
void cmain(long*sp){char**envp=(char**)(sp+2+sp[0]);
  const char*path[2]={"/var/run/IMC_Vmost_socket","/var/run/IMC_Vmost_socket_high"}; int port[2]={5701,5702};
  int ls[2],us[2]={-1,-1},ts[2]={-1,-1};
  for(int i=0;i<2;i++)ls[i]=ulisten(path[i]);
  say("imcrelay: listening, READY\n"); notify(envp,"READY=1"); int tick=0;
  for(;;){struct pfd p[6];int n=0;
    for(int i=0;i<2;i++){p[n++]=(struct pfd){us[i]<0?ls[i]:us[i],1,0}; if(ts[i]>=0)p[n++]=(struct pfd){ts[i],1,0};}
    int r=S3(NR_poll,p,n,5000); if(++tick%4==0||r==0)notify(envp,"WATCHDOG=1"); if(r<=0)continue;
    n=0;for(int i=0;i<2;i++){struct pfd a=p[n++];
      if(us[i]<0){ if(a.rev){us[i]=S3(NR_accept,ls[i],0,0); say("imcrelay: vmostd connected, connecting host\n"); ts[i]=tconn(port[i]); say("imcrelay: host connected\n");} continue;}
      struct pfd b=ts[i]>=0?p[n++]:(struct pfd){-1,0,0};
      if((a.rev&&pump(us[i],ts[i])<0)||(b.rev&&pump(ts[i],us[i])<0)){say("imcrelay: link closed\n");
        S3(NR_close,us[i],0,0);S3(NR_close,ts[i],0,0);us[i]=ts[i]=-1;}}}}
asm(".globl _start\n_start: mov r0, sp\n bl cmain\n mov r7,#1\n svc 0\n");
void*memset(void*d,int c,unsigned n){u8*p=d;while(n--)*p++=(u8)c;return d;}
void*memcpy(void*d,const void*s,unsigned n){u8*p=d;const u8*q=s;while(n--)*p++=*q++;return d;}
