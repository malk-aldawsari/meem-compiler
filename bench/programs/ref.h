/* What a C programmer would keep in a small personal library: views, a growing array, a string map. */
#ifndef REF_H
#define REF_H
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { const char *at; size_t len; } View;
typedef struct { char *name; size_t len; long value; } Slot;
typedef struct { Slot *slots; size_t cap, used; } Map;      /* open addressing, FNV-1a; owns its keys */

static inline void *must(void *p) {
    if (!p) { fputs("out of memory\n", stderr); exit(1); }
    return p;
}

/* PUSH(array, count, capacity, value) */
#define PUSH(a, n, cap, v) do { if ((n) == (cap)) { (cap) = (cap) ? (cap) * 2 : 16; (a) = must(realloc((a), (cap) * sizeof *(a))); } (a)[(n)++] = (v); } while (0)

static inline Slot *map_slot(const Map *m, View v) {
    uint64_t h = 1469598103934665603u;
    for (size_t i = 0; i < v.len; i++) h = (h ^ (unsigned char)v.at[i]) * 1099511628211u;
    size_t i = h & (m->cap - 1);
    while (m->slots[i].name && (m->slots[i].len != v.len || memcmp(m->slots[i].name, v.at, v.len))) i = (i + 1) & (m->cap - 1);
    return &m->slots[i];
}

static inline Slot *map_find(const Map *m, View v) {
    Slot *s = m->cap ? map_slot(m, v) : NULL;
    return s && s->name ? s : NULL;
}

/* The slot of the key; a new one gets 'value'. */
static inline Slot *map_put(Map *m, View v, long value) {
    if (m->used * 2 >= m->cap) {
        Map big = {NULL, m->cap ? m->cap * 2 : 64, m->used};
        big.slots = must(calloc(big.cap, sizeof(Slot)));
        for (size_t i = 0; i < m->cap; i++)
            if (m->slots[i].name) *map_slot(&big, (View){m->slots[i].name, m->slots[i].len}) = m->slots[i];
        free(m->slots);
        *m = big;
    }
    Slot *s = map_slot(m, v);
    if (!s->name) {
        s->name = must(malloc(v.len + 1));
        memcpy(s->name, v.at, v.len);
        s->name[v.len] = 0;
        s->len = v.len;
        s->value = value;
        m->used++;
    }
    return s;
}

static inline void map_free(Map *m) {
    for (size_t i = 0; i < m->cap; i++) free(m->slots[i].name);
    free(m->slots);
}

/* crc32_update(crc32_update(0, "ab"), "cd") is the CRC-32 of "abcd" */
static inline uint32_t crc32_update(uint32_t sum, const char *s, size_t n) {
    static uint32_t table[256];
    if (!table[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? (c >> 1) ^ 0xEDB88320u : c >> 1;
            table[i] = c;
        }
    uint32_t c = ~sum;
    for (size_t i = 0; i < n; i++) c = table[(c ^ (unsigned char)s[i]) & 0xFF] ^ (c >> 8);
    return ~c;
}
#endif
