/* my_compiler/native/stress.c — يفحص native.o كما يُربط (scripts/build-native.sh --check): مخصّص الذاكرة من خيطين بأحجام حتى 20 م.ب، ودوال الذاكرة */
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <malloc.h>
#include <pthread.h>
#include <errno.h>
static __thread uint64_t s; static uint64_t r(void){ s^=s<<13; s^=s>>7; s^=s<<17; return s; }
enum {N=60};
static void *work(void *a){ s=(uintptr_t)a*7919+1; unsigned char *p[N]={0}; size_t n[N]={0}; unsigned char v[N]={0}; long bigs=0;
 for(long i=0;i<60000;i++){ int k=r()%N; size_t m; int c=r()%100; m = c<70? r()%3000 : c<90? r()%300000 : c<97? r()%6000000 : r()%20000000;
  if(p[k]){ for(int j=0;j<8;j++){ size_t at=n[k]? r()%n[k]:0; if(n[k]&&p[k][at]!=v[k]){printf("BAD\n");exit(1);} } if(n[k]&&(p[k][0]!=v[k]||p[k][n[k]-1]!=v[k])){printf("BAD end\n");exit(1);} }
  if(malloc_usable_size(p[k])<n[k]&&p[k]){printf("BAD usable\n");exit(1);}
  int o=r()%10;
  if(o<3){ free(p[k]); p[k]=0; n[k]=0; }
  else if(o<8){ unsigned char *q=realloc(p[k],m); if(m&&!q){printf("null %zu\n",m);exit(1);} size_t keep=n[k]<m?n[k]:m; if(keep&&(q[0]!=v[k]||q[keep-1]!=v[k]||q[keep/2]!=v[k])){printf("BAD realloc\n");exit(1);} if(((uintptr_t)q&4095)==64&&m>=(4u<<20))bigs++; if(m>=16&&(uintptr_t)q&15){printf("align\n");exit(1);} p[k]=q; v[k]=r(); if(q)memset(q,v[k],m); n[k]=q?m:0; }
  else { free(p[k]); p[k]=calloc(m,1); if(m&&(p[k][0]||p[k][m-1]||p[k][m/2])){printf("BAD zero\n");exit(1);} v[k]=0; n[k]=m; }
 }
 for(int k=0;k<N;k++)free(p[k]); return (void*)bigs; }
/* دوال الذاكرة مقابل حلقات بايتاً بايتاً: كل طول قصير، وكل إزاحة، وتداخل memmove */
static void bytes(void){ static unsigned char a[9000],b[9000],c[9000]; s=99;
 for(long i=0;i<400000;i++){ size_t n = r()%3? r()%80 : r()%4200, x=r()%64, y=r()%64; for(int j=0;j<3;j++) a[r()%9000]=r();
  size_t from=x+r()%70, to=x+r()%70;
  memset(b,1,x+n+80); __asm__ volatile("":::"memory"); memcpy(b+y,a+x,n); for(size_t j=0;j<n;j++) if(b[y+j]!=a[x+j]){printf("BAD memcpy\n");exit(1);} if((y&&b[y-1]!=1)||b[y+n]!=1){printf("BAD memcpy ends\n");exit(1);}
  for(size_t j=0;j<n+200;j++) c[j]=b[j]=a[j]; memmove(b+to,b+from,n); for(size_t j=0;j<n+200;j++) if(b[j]!=(j>=to&&j<to+n? c[j-to+from]:c[j])){printf("BAD memmove %zu %zu %zu\n",n,from,to);exit(1);}
  for(size_t j=0;j<n;j++) b[y+j]=a[x+j]; if(n&&r()%2) b[y+r()%n]=r(); int want=0; for(size_t j=0;j<n&&!want;j++) want=(a[x+j]>b[y+j])-(a[x+j]<b[y+j]); int got=memcmp(a+x,b+y,n); if((got>0)-(got<0)!=want){printf("BAD memcmp\n");exit(1);}
  int ch=r()%4? a[x+r()%(n+1)] : r()&255; unsigned char *w=0; for(size_t j=0;j<n&&!w;j++) if(a[x+j]==ch) w=a+x+j; if(memchr(a+x,ch,n)!=w){printf("BAD memchr\n");exit(1);}
 } }
int main(void){ bytes();  pthread_t t[2]; void *b; long all=0; for(long i=0;i<2;i++)pthread_create(t+i,0,work,(void*)(i+1)); for(int i=0;i<2;i++){pthread_join(t[i],&b);all+=(long)b;}
 char *p=realloc(0,8<<20); p=realloc(p,(size_t)1<<62); printf("huge %p errno %d, big %ld\n",(void*)p,errno,all); return 0; }
