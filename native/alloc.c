/* my_compiler/native/alloc.c
 * malloc وأخواتها للملف الساكن (0.24.0): mimalloc، إلا كتلة كبيرة تنمو. mimalloc ينسخها كلها في كل نمو، والنواة تنقل صفحاتها بلا نسخ
 * (mremap)، فقائمة من عشرات الملايين تنمو بسدس الزمن وثلث الذروة. فما بلغ BIG في realloc يصير كتلة من mmap وحدها، قبلها رأس.
 * تُعرف الكتلة برأسها: عنوانها على 64 بايت من أول صفحة، وفي الرأس طابع من عنوانها وحجمها ومن 16 بايتاً عشوائية تعطيها النواة لكل عملية
 * (AT_RANDOM)، فلا تصنعه بيانات البرنامج صدفة. وتُبنى مع mimalloc في وحدة واحدة، فلا نداء زائد في free.
 */
#include "static.c"
#include <sys/mman.h>
#include <sys/auxv.h>
#include <malloc.h>
#include <errno.h>
#include <stdint.h>
#include <string.h>

#define BIG ((size_t)4 << 20)
#define PAGE ((size_t)4096)
#define HEAD ((size_t)64)
#define RARE(x) __builtin_expect(!!(x), 0)
typedef struct { uint64_t mapped, stamp, more; } head_t;
static uint64_t secret[2];

static void read_secret(void) {
    const uint64_t *r = (const uint64_t *)getauxval(AT_RANDOM);
    secret[1] = r ? r[1] : 0x9e3779b97f4a7c15u;
    secret[0] = (r ? r[0] : 0) | 1;
}
static uint64_t mixed(uint64_t x, uint64_t key) { x = (x ^ key) * 0xff51afd7ed558ccdu; x ^= x >> 32; return (x + key) * 0xc4ceb9fe1a85ec53u; }
static void stamp(head_t *h, size_t mapped) {
    h->mapped = mapped; h->stamp = mixed((uintptr_t)h ^ mapped, secret[0]); h->more = mixed((uintptr_t)h + mapped, secret[1]);
}
/* رأس الكتلة إن كانت من mmap، وإلا NULL */
static inline head_t *big(void *p) {
    if (!RARE(((uintptr_t)p & (PAGE - 1)) == HEAD) || !secret[0]) return NULL;
    head_t *h = (head_t *)((char *)p - HEAD);
    return h->stamp == mixed((uintptr_t)h ^ h->mapped, secret[0]) && h->more == mixed((uintptr_t)h + h->mapped, secret[1]) ? h : NULL;
}
static size_t pages(size_t n) { return (n + HEAD + PAGE - 1) & ~(PAGE - 1); }

void *malloc(size_t n) { return mi_malloc(n); }
void *calloc(size_t k, size_t n) { return mi_calloc(k, n); }
void free(void *p) {
    head_t *h = big(p);
    if (RARE(h != NULL)) { int e = errno; munmap(h, h->mapped); errno = e; return; }
    mi_free(p);
}
size_t malloc_usable_size(void *p) {
    head_t *h = big(p);
    return h ? h->mapped - HEAD : mi_usable_size(p);
}
void *realloc(void *p, size_t n) {
    head_t *h = big(p);
    if (h) {
        if (n > PTRDIFF_MAX - PAGE) { errno = ENOMEM; return NULL; }
        if (n < BIG / 2) {                              /* عادت صغيرة: إلى mimalloc */
            void *q = mi_malloc(n);
            if (!q) return NULL;
            memcpy(q, p, n);
            munmap(h, h->mapped);
            return q;
        }
        size_t want = pages(n);
        if (want == h->mapped) return p;
        head_t *to = mremap(h, h->mapped, want, MREMAP_MAYMOVE);
        if (to == MAP_FAILED) { errno = ENOMEM; return NULL; }
        stamp(to, want);
        return (char *)to + HEAD;
    }
    if (RARE(n >= BIG) && p && n <= PTRDIFF_MAX - PAGE) {
        size_t had = mi_usable_size(p);
        if (n <= had) return p;
        if (!secret[0]) read_secret();
        head_t *to = mmap(NULL, pages(n), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (to == MAP_FAILED) { errno = ENOMEM; return NULL; }
        stamp(to, pages(n));
        memcpy((char *)to + HEAD, p, had);
        mi_free(p);
        return (char *)to + HEAD;
    }
    return mi_realloc(p, n);
}
void *reallocarray(void *p, size_t k, size_t n) {
    size_t all;
    if (__builtin_mul_overflow(k, n, &all)) { errno = ENOMEM; return NULL; }
    return realloc(p, all);
}
void *aligned_alloc(size_t a, size_t n) { return mi_aligned_alloc(a, n); }
void *memalign(size_t a, size_t n) { return mi_memalign(a, n); }
int posix_memalign(void **p, size_t a, size_t n) { return mi_posix_memalign(p, a, n); }
void *valloc(size_t n) { return mi_valloc(n); }

/* الأسماء التي تنادي بها musl نفسها */
void *__libc_malloc(size_t n) { return mi_malloc(n); }
void *__libc_calloc(size_t k, size_t n) { return mi_calloc(k, n); }
void *__libc_realloc(void *p, size_t n) { return realloc(p, n); }
void __libc_free(void *p) { free(p); }
void *__libc_memalign(size_t a, size_t n) { return mi_memalign(a, n); }
