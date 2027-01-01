/* The same algorithm in C: line by line, joining lines inside quotes, and going back after a forgotten quote. */
#include "ref.h"
#include <ctype.h>

enum { MOST_LINES = 100, MOST_FIELDS = 64, MOST_LISTED = 10 };
typedef struct { FILE *f; long line, start, resume; char *text, *more; size_t len, cap, more_cap; } Source;
typedef struct { char *name; long lines, quantity, revenue; } Total;
typedef struct { int count, date, region, product, quantity, price; } Columns;

static ssize_t trim_end(char *s, ssize_t n) {
    if (n > 0 && s[n - 1] == '\n') n--;
    if (n > 0 && s[n - 1] == '\r') n--;
    return n;
}

static const char *closing_quote(Source *s, size_t at) {
    const char *end = s->text + s->len, *q = memchr(s->text + at, '"', s->len - at);
    while (q && q + 1 < end && q[1] == '"') q = memchr(q + 2, '"', end - q - 2);
    return q;
}

/* The offset of the closing quote, joining lines while there is none; -1 when it was forgotten. */
static long find_closing(Source *s, size_t at) {
    const char *q = closing_quote(s, at);
    if (q) return q - s->text;
    if (s->line == s->start) s->resume = ftell(s->f);
    while (s->line < s->start + MOST_LINES) {
        s->line++;
        ssize_t n = getline(&s->more, &s->more_cap, s->f);
        if (n < 0) break;
        n = trim_end(s->more, n);
        if (s->len + n + 2 > s->cap) s->text = must(realloc(s->text, s->cap = (s->len + n + 2) * 2));
        size_t joined = s->len + 1;
        s->text[s->len] = '\n';
        memcpy(s->text + joined, s->more, n);
        s->len = joined + n;
        if ((q = closing_quote(s, joined))) return q - s->text;
    }
    return -1;
}

/* Fields are unquoted in place, so their views stay valid until the next record. Offsets are kept while text may move. */
static const char *read_fields(Source *s, View *fields, int *count) {
    size_t from[MOST_FIELDS], len[MOST_FIELDS], at = 0;
    int n = 0;
    for (;; at++) {
        if (n == MOST_FIELDS) return "WrongFieldCount";
        if (at < s->len && s->text[at] == '"') {
            long end = find_closing(s, at + 1);
            if (end < 0) return "UnclosedQuote";
            size_t out = at + 1;
            from[n] = out;
            for (long i = at + 1; i < end; i++) {
                s->text[out++] = s->text[i];
                if (s->text[i] == '"') i++;
            }
            len[n] = out - from[n];
            n++;
            at = end + 1;
            if (at < s->len && s->text[at] != ',') return "BadQuote";
        } else {
            char *c = memchr(s->text + at, ',', s->len - at);
            size_t end = c ? (size_t)(c - s->text) : s->len;
            if (memchr(s->text + at, '"', end - at)) return "BadQuote";
            from[n] = at;
            len[n++] = end - at;
            at = end;
        }
        if (at == s->len) break;
    }
    for (int i = 0; i < n; i++) fields[i] = (View){s->text + from[i], len[i]};
    *count = n;
    return NULL;
}

/* 1 for a record, 0 at the end, and *error is set for a damaged one. */
static int next_record(Source *s, View *fields, int *count, const char **error) {
    s->start = ++s->line;
    ssize_t n = getline(&s->text, &s->cap, s->f);
    if (n < 0) return 0;
    s->len = trim_end(s->text, n);
    *error = read_fields(s, fields, count);
    if (*error && s->line != s->start) { s->line = s->start; fseek(s->f, s->resume, SEEK_SET); }
    return 1;
}

static long digits(View v) {
    if (v.len == 0 || v.len > 12) return -1;
    long n = 0;
    for (size_t i = 0; i < v.len; i++) {
        if (v.at[i] < '0' || v.at[i] > '9') return -1;
        n = n * 10 + v.at[i] - '0';
    }
    return n;
}

static long parse_price(View v) {
    const char *dot = memchr(v.at, '.', v.len);
    if (!dot) { long n = digits(v); return n < 0 ? -1 : n * 100; }
    View part = {dot + 1, v.at + v.len - dot - 1};
    long whole = digits((View){v.at, dot - v.at}), p = digits(part);
    if (whole < 0 || p < 0 || part.len > 2) return -1;
    return whole * 100 + (part.len == 1 ? p * 10 : p);
}

static const char *parse_sale(View *f, int n, const Columns *c, long *quantity, long *price) {
    if (n != c->count) return "WrongFieldCount";
    View d = f[c->date];
    if (d.len != 10 || d.at[4] != '-' || d.at[7] != '-' || digits((View){d.at, 4}) < 0) return "BadDate";
    long month = digits((View){d.at + 5, 2}), day = digits((View){d.at + 8, 2});
    if (month < 1 || month > 12 || day < 1 || day > 31) return "BadDate";
    *quantity = digits(f[c->quantity]);
    if (*quantity < 0 || *quantity > 1000000) return "BadQuantity";
    *price = parse_price(f[c->price]);
    return *price < 0 || *price > 100000000 ? "BadPrice" : NULL;
}

static View trim(View v) {
    while (v.len && isspace((unsigned char)v.at[0])) { v.at++; v.len--; }
    while (v.len && isspace((unsigned char)v.at[v.len - 1])) v.len--;
    return v;
}

static int earns_more(const void *a, const void *b) {
    const Total *x = a, *y = b;
    if (x->revenue != y->revenue) return x->revenue > y->revenue ? -1 : 1;
    return strcmp(x->name, y->name);
}

static int column(View *header, int n, const char *name) {
    for (int i = 0; i < n; i++) if (header[i].len == strlen(name) && !memcmp(header[i].at, name, header[i].len)) return i;
    fprintf(stderr, "no column %s\n", name);
    exit(1);
}

int main(int argc, char **argv) {
    Source s = {0};
    if (argc != 4 || !(s.f = fopen(argv[3], "r"))) { perror("ref"); return 1; }
    const char *by = argv[2], *error = NULL;
    View fields[MOST_FIELDS];
    int n;
    if (!next_record(&s, fields, &n, &error) || error) return 1;
    Columns c = {n, column(fields, n, "date"), column(fields, n, "region"), column(fields, n, "product"),
                 column(fields, n, "quantity"), column(fields, n, "price")};
    Map index = {0};
    Total *totals = NULL;
    size_t used = 0, cap = 0;
    long records = 0, damaged = 0;
    char complaints[MOST_LISTED][64];
    while (next_record(&s, fields, &n, &error)) {
        long quantity, price;
        if (!error && n == 1 && fields[0].len == 0) continue;
        if (!error) error = parse_sale(fields, n, &c, &quantity, &price);
        if (error) {
            if (damaged++ < MOST_LISTED) snprintf(complaints[damaged - 1], 64, "  line %ld: %s", s.start, error);
            continue;
        }
        View name = !strcmp(by, "month") ? (View){fields[c.date].at, 7} : trim(fields[!strcmp(by, "region") ? c.region : c.product]);
        Slot *slot = map_put(&index, name, (long)used);
        if (slot->value == (long)used) PUSH(totals, used, cap, ((Total){slot->name, 0, 0, 0}));
        Total *t = &totals[slot->value];
        t->lines++;
        t->quantity += quantity;
        t->revenue += quantity * price;
        records++;
    }
    qsort(totals, used, sizeof(Total), earns_more);
    printf("        revenue    quantity    sales  %s\n", by);
    for (size_t i = 0; i < used; i++) {
        for (char *p = totals[i].name; *p; p++) if (*p == '\n') *p = ' ';
        printf("%12ld.%02ld%12ld%9ld  %s\n", totals[i].revenue / 100, totals[i].revenue % 100, totals[i].quantity, totals[i].lines, totals[i].name);
    }
    printf("\nrecords: %ld\ndamaged: %ld\n", records, damaged);
    for (long i = 0; i < damaged && i < MOST_LISTED; i++) puts(complaints[i]);
    if (damaged > MOST_LISTED) puts("  ...");
    free(totals); map_free(&index); free(s.text); free(s.more); fclose(s.f);
}
