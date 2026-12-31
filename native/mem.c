/* my_compiler/native/mem.c
 * memcpy و memmove و memcmp و memchr للملف الساكن (0.24.0): نسخ musl بايتاً بايتاً أو بـ rep movsq بطيئة في النصوص القصيرة، وهي أكثر ما في
 * برامج ميم. SSE2 وحدها (كل x86-64)، ولا تقرأ بايتاً خارج [p, p + n). تُبنى مع mimalloc في native.o (scripts/build-native.sh).
 */
#include <stddef.h>
#include <stdint.h>
#include <emmintrin.h>
typedef uint64_t __attribute__((may_alias, aligned(1))) u64; typedef uint32_t __attribute__((may_alias, aligned(1))) u32; typedef uint16_t __attribute__((may_alias, aligned(1))) u16;
#define L(p) _mm_loadu_si128((const __m128i *)(p))
#define S(p, v) _mm_storeu_si128((__m128i *)(p), v)

void *memcpy(void *restrict to, const void *restrict from, size_t n) {
    char *d = to; const char *s = from;
    if (n <= 16) {
        if (n >= 8) { uint64_t a = *(u64 *)s, b = *(u64 *)(s + n - 8); *(u64 *)d = a; *(u64 *)(d + n - 8) = b; return to; }
        if (n >= 4) { uint32_t a = *(u32 *)s, b = *(u32 *)(s + n - 4); *(u32 *)d = a; *(u32 *)(d + n - 4) = b; return to; }
        if (n) { char a = s[0], b = s[n / 2], c = s[n - 1]; d[0] = a; d[n / 2] = b; d[n - 1] = c; }
        return to;
    }
    if (n <= 32) { __m128i a = L(s), b = L(s + n - 16); S(d, a); S(d + n - 16, b); return to; }
    if (n >= 2048) { __asm__ volatile("rep movsb" : "+D"(to), "+S"(from), "+c"(n) : : "memory"); return d; }
    __m128i e = L(s + n - 32), f = L(s + n - 16);
    char *stop = d + n - 32;
    do { __m128i a = L(s), b = L(s + 16); S(d, a); S(d + 16, b); s += 32; d += 32; } while (d < stop);
    S(stop, e); S(stop + 16, f);
    return to;
}
int memcmp(const void *x, const void *y, size_t n) {
    const unsigned char *a = x, *b = y;
    while (n >= 16) {
        unsigned m = _mm_movemask_epi8(_mm_cmpeq_epi8(L(a), L(b))) ^ 0xffff;
        if (m) { unsigned i = __builtin_ctz(m); return a[i] - b[i]; }
        a += 16; b += 16; n -= 16;
    }
    if (n >= 8) {
        uint64_t p = *(u64 *)a, q = *(u64 *)b;
        if (p != q) { p = __builtin_bswap64(p); q = __builtin_bswap64(q); return p < q ? -1 : 1; }
        a += 8; b += 8; n -= 8;
    }
    if (n >= 4) {
        uint32_t p = *(u32 *)a, q = *(u32 *)b;
        if (p != q) { p = __builtin_bswap32(p); q = __builtin_bswap32(q); return p < q ? -1 : 1; }
        a += 4; b += 4; n -= 4;
    }
    for (; n; n--, a++, b++) if (*a != *b) return *a - *b;
    return 0;
}
void *memchr(const void *x, int c, size_t n) {
    const unsigned char *a = x;
    __m128i want = _mm_set1_epi8((char)c);
    while (n >= 16) {
        unsigned m = _mm_movemask_epi8(_mm_cmpeq_epi8(L(a), want));
        if (m) return (void *)(a + __builtin_ctz(m));
        a += 16; n -= 16;
    }
    for (; n; n--, a++) if (*a == (unsigned char)c) return (void *)a;
    return 0;
}
void *memmove(void *to, const void *from, size_t n) {
    char *d = to; const char *s = from;
    if (n <= 32 || (uintptr_t)d - (uintptr_t)s >= n) return memcpy(to, from, n);     /* <=32: memcpy reads all of it before it writes */
    __m128i e = L(s), f = L(s + 16);                                                /* d is inside [s, s + n): from the end */
    char *p = d + n; const char *q = s + n;
    while (p - d > 32) { __m128i a = L(q - 16), b = L(q - 32); S(p - 16, a); S(p - 32, b); p -= 32; q -= 32; }
    S(d, e); S(d + 16, f);
    return to;
}
/* يطلبها mimalloc من libgcc، وليست في سلسلة الأدوات */
int __popcountdi2(unsigned long x) {
    x -= (x >> 1) & 0x5555555555555555UL;
    x = (x & 0x3333333333333333UL) + ((x >> 2) & 0x3333333333333333UL);
    x = (x + (x >> 4)) & 0x0f0f0f0f0f0f0f0fUL;
    return (int)((x * 0x0101010101010101UL) >> 56);
}
