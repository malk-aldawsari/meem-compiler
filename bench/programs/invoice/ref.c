/* The same integer arithmetic in C. */
#include "ref.h"
#include <ctype.h>

typedef struct { long amount, rate; } Item;
typedef struct { char number[64], date[32]; int has_customer; long discount; Item *items; size_t used, cap; } Invoice;
typedef struct { long count, refused, amount, vat, total; } Batch;

static View trim(View v) {
    while (v.len && isspace((unsigned char)v.at[0])) { v.at++; v.len--; }
    while (v.len && isspace((unsigned char)v.at[v.len - 1])) v.len--;
    return v;
}

static long decimal(View v, int places, long largest) {
    long n = 0;
    int after = -1;
    if (v.len == 0 || v.at[0] == '.') return -1;
    for (size_t i = 0; i < v.len; i++) {
        if (v.at[i] == '.' && after < 0) { after = 0; continue; }
        if (v.at[i] < '0' || v.at[i] > '9') return -1;
        n = n * 10 + v.at[i] - '0';
        if (n > largest) return -1;
        if (after >= 0) after++;
    }
    if (after == 0 || after > places) return -1;
    for (int i = after < 0 ? 0 : after; i < places; i++) n *= 10;
    return n > largest ? -1 : n;
}

static long parse_rate(View v) { return v.len && v.at[v.len - 1] == '%' ? decimal((View){v.at, v.len - 1}, 2, 10000) : -1; }
static long share(long amount, long part, long whole) { return (amount * part + whole / 2) / whole; }

static const char *money(long n, char *out) {
    char digits[24];
    int len = snprintf(digits, sizeof digits, "%ld", n / 100), o = 0;
    for (int i = 0; i < len; i++) { if (i && (len - i) % 3 == 0) out[o++] = ','; out[o++] = digits[i]; }
    sprintf(out + o, ".%02ld", n % 100);
    return out;
}

static int parse_item(View v, Invoice *inv) {
    View part[4];
    for (int i = 0; i < 4; i++) {
        const char *bar = memchr(v.at, '|', v.len);
        if ((i == 3) != (bar == NULL)) return 0;
        const char *stop = bar ? bar : v.at + v.len;
        part[i] = trim((View){v.at, stop - v.at});
        if (bar) v = (View){bar + 1, v.at + v.len - bar - 1};
    }
    long q = decimal(part[1], 3, 1000000000), p = decimal(part[2], 2, 1000000000), r = parse_rate(part[3]);
    if (!part[0].len || q <= 0 || p < 0 || r < 0) return 0;
    PUSH(inv->items, inv->used, inv->cap, ((Item){share(p, q, 1000), r}));
    return 1;
}

static int is(View v, const char *s) { return v.len == strlen(s) && !memcmp(v.at, s, v.len); }

static int add_line(Invoice *inv, View name, View value) {
    if (is(name, "item")) return parse_item(value, inv);
    if (!value.len) return 0;
    if (is(name, "date")) { if (inv->date[0]) return 0; snprintf(inv->date, sizeof inv->date, "%.*s", (int)value.len, value.at); return 1; }
    if (is(name, "customer")) return !inv->has_customer++;
    if (is(name, "discount")) return inv->discount < 0 && (inv->discount = parse_rate(value)) >= 0;
    return 0;
}

static void finish(Batch *b, Invoice *inv) {
    long amount = 0, discount = 0, vat = 0, rates[64], nets[64], off = inv->discount < 0 ? 0 : inv->discount;
    int n = 0;
    if (!inv->number[0] || !inv->date[0] || !inv->has_customer || !inv->used) { b->refused++; return; }
    for (size_t i = 0; i < inv->used; i++) {
        amount += inv->items[i].amount;
        if (amount > 100000000000000) { b->refused++; return; }
        long so_far = share(amount, off, 10000), net = inv->items[i].amount - (so_far - discount);
        discount = so_far;
        int k = 0;
        while (k < n && rates[k] != inv->items[i].rate) k++;
        if (k == n) { if (n == 64) abort(); rates[n] = inv->items[i].rate; nets[n++] = 0; }
        nets[k] += net;
    }
    for (int k = 0; k < n; k++) vat += share(nets[k], rates[k], 10000);
    b->count++; b->amount += amount - discount; b->vat += vat; b->total += amount - discount + vat;
    char text[40];
    printf("%s %s %s\n", inv->number, inv->date, money(amount - discount + vat, text));
}

int main(int argc, char **argv) {
    FILE *f = argc > 1 ? fopen(argv[argc - 1], "r") : NULL;
    if (!f) { perror("ref"); return 1; }
    Batch b = {0};
    Invoice inv = {0};
    int open = 0;
    char *line = NULL, text[40];
    size_t cap = 0;
    ssize_t n;
    while ((n = getline(&line, &cap, f)) > 0) {
        View v = trim((View){line, n});
        if (!v.len || v.at[0] == '#') continue;
        const char *colon = memchr(v.at, ':', v.len);
        View name = {v.at, colon ? (size_t)(colon - v.at) : 0};
        View value = colon ? trim((View){colon + 1, v.at + v.len - colon - 1}) : (View){v.at, 0};
        if (is(name, "invoice")) {
            if (open) finish(&b, &inv);
            open = 1;
            inv.date[0] = 0; inv.has_customer = 0; inv.discount = -1; inv.used = 0;
            snprintf(inv.number, sizeof inv.number, "%.*s", (int)value.len, value.at);
        } else if (open && !add_line(&inv, name, value)) { b.refused++; open = 0; }
    }
    if (open) finish(&b, &inv);
    printf("invoices: %ld\nrefused: %ld\n", b.count, b.refused);
    printf("before VAT: %s\n", money(b.amount, text));
    printf("VAT: %s\n", money(b.vat, text));
    printf("total: %s\n", money(b.total, text));
    free(inv.items); free(line); fclose(f);
}
