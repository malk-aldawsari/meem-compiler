/* The same in C: cells in one array, and a formula keeps the numbers of its cells, found once when it is read.
   It trusts its input but for brackets: this is the program that the other one is timed against. */
#include "ref.h"
#include <math.h>

typedef struct { int problem; double value; } Value;            /* problem: 0 a number, then EMPTY DIV NUM CYCLE */
enum { NUMBER, EMPTY, DIV, NUM, CYCLE };
typedef struct Node Node;
struct Node { char kind; double value; int function; size_t first, count, cap; Node **parts; };     /* n c : - o f */
typedef struct { Node *formula; Value value; size_t *needs, need_count, need_cap, *readers, reader_count, reader_cap; long waits; char name[16]; long order; } Cell;

static Cell *cells; static size_t cell_count, cell_cap;
static Map numbers;
static size_t *areas; static size_t area_count, area_cap;       /* the cells of every range, in a row */
static size_t *changed, changed_count, changed_cap;
static const char *at;
static const char *functions[] = {"SUM", "MIN", "MAX", "COUNT", "AVG", "IF"};

static size_t cell_of(const char *name, size_t len) {
    size_t before = numbers.used;
    Slot *s = map_put(&numbers, (View){name, len}, (long)cell_count);
    if (numbers.used != before) {
        Cell c = {.value = {EMPTY, 0}};
        long column = 0;
        size_t i = 0;
        for (; name[i] >= 'A'; i++) column = column * 26 + name[i] - 64;
        memcpy(c.name, name, len);
        c.order = strtol(c.name + i, NULL, 10) * 100000 + column;
        PUSH(cells, cell_count, cell_cap, c);
    }
    return (size_t)s->value;
}

static char here(void) { while (*at == ' ') at++; return *at; }
static Node *node(char kind) { Node *n = must(calloc(1, sizeof *n)); n->kind = kind; return n; }
static void adopt(Node *n, Node *part) { if (part) PUSH(n->parts, n->count, n->cap, part); }
static Node *read_level(int level);

static size_t word(void) { here(); return strspn(at, "ABCDEFGHIJKLMNOPQRSTUVWXYZ.0123456789"); }

static Node *read_argument(void) {
    size_t n = word();
    if (*at < 'A' || at[n] != ':') return read_level(0);
    Node *area = node(':');
    char name[16];
    long c1 = 0, c2 = 0, r1, r2;
    while (*at >= 'A') c1 = c1 * 26 + *at++ - 64;
    r1 = strtol(at, (char **)&at, 10);
    at++;
    while (*at >= 'A') c2 = c2 * 26 + *at++ - 64;
    r2 = strtol(at, (char **)&at, 10);
    area->first = area_count;
    for (long r = r1; r <= r2; r++) for (long c = c1; c <= c2; c++) {
        char letters[4] = {0};
        int k = 3;
        for (long x = c; x > 0; x = (x - 1) / 26) letters[--k] = (char)('A' + (x - 1) % 26);
        int len = snprintf(name, sizeof name, "%.*s%ld", 3 - k, letters + k, r);
        size_t cell = cell_of(name, len);
        PUSH(areas, area_count, area_cap, cell);
    }
    area->value = (double)(area_count - area->first);
    return area;
}

static Node *read_part(void) {
    if (here() == '-') { at++; Node *n = node('-'); adopt(n, read_part()); return n; }
    if (*at == '(') { at++; Node *n = read_level(0); if (here() == ')') at++; return n; }
    size_t len = word();
    if (*at >= 'A' && at[len] == '(') {
        Node *n = node('f');
        while (strncmp(at, functions[n->function], len) || functions[n->function][len]) n->function++;
        at += len;
        do { at++; adopt(n, read_argument()); } while (here() == ',');
        at++;
        return n;
    }
    Node *n = node(*at >= 'A' ? 'c' : 'n');
    if (n->kind == 'c') { n->first = cell_of(at, len); at += len; }
    else n->value = strtod(at, (char **)&at);
    return n;
}

static Node *read_level(int level) {
    static const char *marks[] = {"<>", "<=", ">=", "=", "<", ">", "+", "-", "*", "/"};
    static const int levels[] = {0, 0, 0, 0, 0, 0, 1, 1, 2, 2};
    if (level == 3) return read_part();
    Node *left = read_level(level + 1);
    for (;;) {
        int i = 0;
        here();
        while (i < 10 && (levels[i] != level || strncmp(at, marks[i], strlen(marks[i])))) i++;
        if (i == 10) return left;
        at += strlen(marks[i]);
        Node *n = node('o');
        n->function = i;
        adopt(n, left);
        adopt(n, read_level(level + 1));
        left = n;
    }
}

static void free_node(Node *n) { if (!n) return; for (size_t i = 0; i < n->count; i++) free_node(n->parts[i]); free(n->parts); free(n); }

static void need(size_t cell, size_t other) {
    Cell *c = &cells[cell];
    for (size_t i = 0; i < c->need_count; i++) if (c->needs[i] == other) return;
    PUSH(c->needs, c->need_count, c->need_cap, other);
    Cell *o = &cells[other];
    PUSH(o->readers, o->reader_count, o->reader_cap, cell);
}

static void find_needs(size_t cell, const Node *n) {
    if (n->kind == 'c') need(cell, n->first);
    if (n->kind == ':') for (size_t i = 0; i < (size_t)n->value; i++) need(cell, areas[n->first + i]);
    for (size_t i = 0; i < n->count; i++) find_needs(cell, n->parts[i]);
}

static void change(size_t cell, const char *text) {
    at = text;
    Node *made = here() ? read_level(0) : NULL;
    Cell *c = &cells[cell];
    for (size_t i = 0; i < c->need_count; i++) {
        Cell *o = &cells[c->needs[i]];
        size_t k = 0;
        while (o->readers[k] != cell) k++;
        o->readers[k] = o->readers[--o->reader_count];
    }
    c->need_count = 0;
    free_node(c->formula);
    c->formula = made;
    if (made) find_needs(cell, made);
    PUSH(changed, changed_count, changed_cap, cell);
}

static Value checked(double x) { return (Value){isfinite(x) ? NUMBER : NUM, x}; }

static Value evaluate(const Node *n) {
    if (n->kind == 'n') return (Value){NUMBER, n->value};
    if (n->kind == 'c') { Value v = cells[n->first].value; return v.problem == EMPTY ? (Value){NUMBER, 0} : v; }
    if (n->kind == '-') { Value v = evaluate(n->parts[0]); v.value = -v.value; return v; }
    if (n->kind == 'o') {
        Value a = evaluate(n->parts[0]);
        if (a.problem) return a;
        Value b = evaluate(n->parts[1]);
        if (b.problem) return b;
        double x = a.value, y = b.value;
        switch (n->function) {
        case 0: return checked(x != y); case 1: return checked(x <= y); case 2: return checked(x >= y); case 3: return checked(x == y);
        case 4: return checked(x < y); case 5: return checked(x > y); case 6: return checked(x + y); case 7: return checked(x - y); case 8: return checked(x * y);
        default: return y == 0 ? (Value){DIV, 0} : checked(x / y);
        }
    }
    if (n->function == 5) { Value t = evaluate(n->parts[0]); return t.problem ? t : evaluate(n->parts[t.value != 0 ? 1 : 2]); }
    double sum = 0, least = 0, most = 0;
    long count = 0;
    int problem = 0;
    for (size_t i = 0; i < n->count; i++) {
        const Node *p = n->parts[i];
        size_t size = p->kind == ':' ? (size_t)p->value : 1;
        for (size_t k = 0; k < size; k++) {
            Value v = p->kind == ':' ? cells[areas[p->first + k]].value : evaluate(p);
            if (v.problem == EMPTY) continue;
            if (v.problem) { if (!problem) problem = v.problem; continue; }
            if (!count || v.value < least) least = v.value;
            if (!count || v.value > most) most = v.value;
            count++;
            sum += v.value;
        }
    }
    if (problem) return (Value){problem, 0};
    switch (n->function) { case 0: return checked(sum); case 1: return checked(least); case 2: return checked(most); case 3: return checked((double)count); default: return count ? checked(sum / (double)count) : (Value){DIV, 0}; }
}

static void work_out(void) {
    static size_t *reached, reached_count, reached_cap, *ready, ready_count, ready_cap;
    reached_count = ready_count = 0;
    for (size_t i = 0; i < changed_count; i++) if (!cells[changed[i]].waits) { cells[changed[i]].waits = 1; PUSH(reached, reached_count, reached_cap, changed[i]); }
    for (size_t i = 0; i < reached_count; i++) {
        Cell *c = &cells[reached[i]];
        for (size_t k = 0; k < c->reader_count; k++) { Cell *r = &cells[c->readers[k]]; if (!r->waits) { r->waits = 1; PUSH(reached, reached_count, reached_cap, c->readers[k]); } r->waits++; }
    }
    for (size_t i = 0; i < reached_count; i++) if (cells[reached[i]].waits == 1) PUSH(ready, ready_count, ready_cap, reached[i]);
    for (size_t i = 0; i < ready_count; i++) {
        Cell *c = &cells[ready[i]];
        c->value = c->formula ? evaluate(c->formula) : (Value){EMPTY, 0};
        for (size_t k = 0; k < c->need_count; k++) if (cells[c->needs[k]].value.problem == CYCLE) c->value.problem = CYCLE;
        for (size_t k = 0; k < c->reader_count; k++) if (--cells[c->readers[k]].waits == 1) PUSH(ready, ready_count, ready_cap, c->readers[k]);
        c->waits = 0;
    }
    for (size_t i = 0; i < reached_count; i++) if (cells[reached[i]].waits) { cells[reached[i]].waits = 0; cells[reached[i]].value.problem = CYCLE; }
    changed_count = 0;
}

static void tell(const Cell *c) {
    static const char *names[] = {"", "", "#DIV", "#NUM", "#CYCLE"};
    if (c->value.problem == EMPTY) { printf("%s is empty\n", c->name); return; }
    if (c->value.problem) { printf("%s %s\n", c->name, names[c->value.problem]); return; }
    char out[40];
    for (int digits = 15; digits <= 17; digits++) { snprintf(out, sizeof out, "%.*g", digits, c->value.value); if (strtod(out, NULL) == c->value.value) break; }
    printf("%s %s%s\n", c->name, out, strpbrk(out, ".e") ? "" : ".0");
}

static int by_order(const void *a, const void *b) { long x = cells[*(const size_t *)a].order, y = cells[*(const size_t *)b].order; return (x > y) - (x < y); }

int main(void) {
    char *line = NULL;
    size_t cap = 0;
    ssize_t len;
    while ((len = getline(&line, &cap, stdin)) > 0) {
        if (line[len - 1] == '\n') line[--len] = 0;
        if (!len || *line == '#') continue;
        if (*line != '?') { size_t n = strcspn(line, " ="); change(cell_of(line, n), strchr(line, '=') + 1); continue; }
        work_out();
        if (len > 1) { tell(&cells[cell_of(line + 2, len - 2)]); continue; }
        size_t *places = must(malloc((cell_count + 1) * sizeof *places)), count = 0;
        for (size_t i = 0; i < cell_count; i++) if (cells[i].formula) places[count++] = i;
        qsort(places, count, sizeof *places, by_order);
        for (size_t i = 0; i < count; i++) tell(&cells[places[i]]);
        free(places);
    }
    for (size_t i = 0; i < cell_count; i++) { free_node(cells[i].formula); free(cells[i].needs); free(cells[i].readers); }
    free(cells); free(areas); free(changed); free(line);
    map_free(&numbers);
}
