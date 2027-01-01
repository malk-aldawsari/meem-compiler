/* The same algorithm in C: one pass with getline, two hash tables, and a short sorted list. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { LIMIT = 10 };

typedef struct { const char *at; size_t len; } View;
typedef struct { char *name; size_t len; long count; } Slot;
typedef struct { Slot *slots; size_t cap, used; } Table;
typedef struct { long millis, line; char *path; } Slow;
typedef struct { View address, path; long status, bytes, millis; } Entry;

static void *check(void *p) {
    if (!p) { fputs("out of memory\n", stderr); exit(1); }
    return p;
}

static char *dup_view(View v) { return check(strndup(v.at, v.len)); }

static Slot *find_slot(Table *t, View v) {
    uint64_t h = 1469598103934665603u;
    for (size_t i = 0; i < v.len; i++) h = (h ^ (unsigned char)v.at[i]) * 1099511628211u;
    size_t i = h & (t->cap - 1);
    while (t->slots[i].name && (t->slots[i].len != v.len || memcmp(t->slots[i].name, v.at, v.len)))
        i = (i + 1) & (t->cap - 1);
    return &t->slots[i];
}

static void grow(Table *t) {
    Table bigger = {check(calloc(t->cap ? t->cap * 2 : 1024, sizeof(Slot))), t->cap ? t->cap * 2 : 1024, t->used};
    for (size_t i = 0; i < t->cap; i++)
        if (t->slots[i].name) *find_slot(&bigger, (View){t->slots[i].name, t->slots[i].len}) = t->slots[i];
    free(t->slots);
    *t = bigger;
}

static void count_one(Table *t, View v) {
    if (t->used * 2 >= t->cap) grow(t);
    Slot *s = find_slot(t, v);
    if (!s->name) { s->name = dup_view(v); s->len = v.len; t->used++; }
    s->count++;
}

static int parse_digits(View v, long *out) {
    if (v.len == 0 || v.len > 15) return 0;
    long n = 0;
    for (size_t i = 0; i < v.len; i++) {
        if (v.at[i] < '0' || v.at[i] > '9') return 0;
        n = n * 10 + (v.at[i] - '0');
    }
    *out = n;
    return 1;
}

/* Splits at every space into exactly 'want' parts. */
static int split(View v, View *parts, int want) {
    const char *end = v.at + v.len;
    for (int i = 0; i < want; i++) {
        const char *space = memchr(v.at, ' ', end - v.at);
        if ((i == want - 1) != (space == NULL)) return 0;
        const char *stop = space ? space : end;
        parts[i] = (View){v.at, stop - v.at};
        v.at = stop + 1;
    }
    return 1;
}

static int parse_entry(View line, Entry *e) {
    const char *end = line.at + line.len;
    const char *open = memchr(line.at, '"', line.len);
    if (!open) return 0;
    const char *close = memchr(open + 1, '"', end - open - 1);
    if (!close) return 0;
    const char *space = memchr(line.at, ' ', open - line.at);
    if (!space || space == line.at) return 0;
    e->address = (View){line.at, space - line.at};
    View words[3], f[4];
    if (!split((View){open + 1, close - open - 1}, words, 3) || words[1].len == 0 || words[1].at[0] != '/') return 0;
    const char *query = memchr(words[1].at, '?', words[1].len);
    e->path = (View){words[1].at, query ? (size_t)(query - words[1].at) : words[1].len};
    if (!split((View){close + 1, end - close - 1}, f, 4) || f[0].len) return 0;
    if (!parse_digits(f[1], &e->status) || e->status < 100 || e->status > 599 || !parse_digits(f[2], &e->bytes)) return 0;
    const char *point = memchr(f[3].at, '.', f[3].len);
    if (!point || f[3].at + f[3].len - point != 4) return 0;
    long seconds, millis;
    if (!parse_digits((View){f[3].at, point - f[3].at}, &seconds) || !parse_digits((View){point + 1, 3}, &millis)) return 0;
    e->millis = seconds * 1000 + millis;
    return 1;
}

static int slow_count;
static Slow slowest[LIMIT];

static void add_slow(const Entry *e, long line) {
    if (slow_count == LIMIT) {
        if (slowest[LIMIT - 1].millis >= e->millis) return;
        free(slowest[--slow_count].path);
    }
    int at = slow_count++;
    for (; at > 0 && slowest[at - 1].millis < e->millis; at--) slowest[at] = slowest[at - 1];
    slowest[at] = (Slow){e->millis, line, dup_view(e->path)};
}

static int more_often(const void *a, const void *b) {
    const Slot *x = a, *y = b;
    if (x->count != y->count) return x->count > y->count ? -1 : 1;
    return strcmp(x->name, y->name);
}

static void print_top(Table *t) {
    size_t n = 0;
    for (size_t i = 0; i < t->cap; i++) if (t->slots[i].name) t->slots[n++] = t->slots[i];
    qsort(t->slots, n, sizeof(Slot), more_often);
    for (size_t i = 0; i < n && i < LIMIT; i++) printf("  %8ld %s\n", t->slots[i].count, t->slots[i].name);
    for (size_t i = 0; i < n; i++) free(t->slots[i].name);
    free(t->slots);
}

int main(int argc, char **argv) {
    FILE *f = argc == 2 ? fopen(argv[1], "r") : NULL;
    if (!f) { perror("ref"); return 1; }
    Table addresses = {0}, failing = {0};
    long entries = 0, bad = 0, sent = 0, classes[5] = {0}, number = 0;
    char *buf = NULL;
    size_t cap = 0;
    ssize_t n;
    while ((n = getline(&buf, &cap, f)) > 0) {
        number++;
        if (buf[n - 1] == '\n') n--;
        if (n > 0 && buf[n - 1] == '\r') n--;
        Entry e;
        if (!parse_entry((View){buf, n}, &e)) { bad++; continue; }
        entries++;
        sent += e.bytes;
        classes[e.status / 100 - 1]++;
        count_one(&addresses, e.address);
        if (e.status >= 500) count_one(&failing, e.path);
        add_slow(&e, number);
    }
    free(buf);
    fclose(f);
    printf("entries: %ld\nbad lines: %ld\nbytes sent: %ld\n\nstatus:\n", entries, bad, sent);
    for (int i = 0; i < 5; i++) printf("  %dxx %ld\n", i + 1, classes[i]);
    puts("\npaths with server errors:");
    print_top(&failing);
    puts("\nslowest requests (ms, line, path):");
    for (int i = 0; i < slow_count; i++) { printf("  %8ld %ld %s\n", slowest[i].millis, slowest[i].line, slowest[i].path); free(slowest[i].path); }
    puts("\nbusiest addresses:");
    print_top(&addresses);
}
