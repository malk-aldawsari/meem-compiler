/* The same algorithm in C, with the same arrays. */
#include "ref.h"

typedef struct { int from, to, metres, speed; } Road;
typedef struct { long cost, place; } Item;
typedef struct { Item *at; size_t used, cap; } Heap;

static Map numbers;
static char **names;
static size_t name_count, name_cap;
static int *first, *goes_to;
static long *metres, *millis;

static int before(const Item *x, const Item *y) { return x->cost != y->cost ? x->cost < y->cost : x->place < y->place; }

static void push(Heap *h, Item item) {
    PUSH(h->at, h->used, h->cap, item);
    size_t i = h->used - 1;
    for (; i > 0 && before(&item, &h->at[(i - 1) / 2]); i = (i - 1) / 2) h->at[i] = h->at[(i - 1) / 2];
    h->at[i] = item;
}

static Item pop(Heap *h) {
    Item top = h->at[0], last = h->at[--h->used];
    size_t i = 0;
    for (;;) {
        size_t child = 2 * i + 1;
        if (child >= h->used) break;
        if (child + 1 < h->used && before(&h->at[child + 1], &h->at[child])) child++;
        if (!before(&h->at[child], &last)) break;
        h->at[i] = h->at[child];
        i = child;
    }
    h->at[i] = last;
    return top;
}

static int place_number(const char *name) {
    Slot *s = map_put(&numbers, (View){name, strlen(name)}, (long)name_count);
    if (s->value == (long)name_count) PUSH(names, name_count, name_cap, s->name);
    return (int)s->value;
}

static void read_map(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) { perror(path); exit(1); }
    Road *roads = NULL;
    size_t count = 0, cap = 0, line_cap = 0;
    char *line = NULL;
    while (getline(&line, &line_cap, f) > 0) {
        char *w[7], *save = NULL;
        int n = 0;
        for (char *p = strtok_r(line, " \r\n", &save); p && n < 7; p = strtok_r(NULL, " \r\n", &save)) w[n++] = p;
        if (n == 0 || w[0][0] == '#') continue;
        if (n < 5 || n > 6 || strcmp(w[0], "road")) { fputs("a bad line\n", stderr); exit(1); }
        Road r = {place_number(w[1]), 0, atoi(w[3]), atoi(w[4])};
        r.to = place_number(w[2]);
        if (r.speed < 1) { fputs("a bad speed\n", stderr); exit(1); }
        PUSH(roads, count, cap, r);
        if (n == 5) PUSH(roads, count, cap, ((Road){r.to, r.from, r.metres, r.speed}));
    }
    free(line);
    fclose(f);
    first = must(calloc(name_count + 2, sizeof *first));
    goes_to = must(malloc((count + 1) * sizeof *goes_to));
    metres = must(malloc((count + 1) * sizeof *metres));
    millis = must(malloc((count + 1) * sizeof *millis));
    for (size_t i = 0; i < count; i++) first[roads[i].from + 2]++;
    for (size_t i = 1; i < name_count + 2; i++) first[i] += first[i - 1];
    for (size_t i = 0; i < count; i++) {
        int at = first[roads[i].from + 1]++;
        goes_to[at] = roads[i].to;
        metres[at] = roads[i].metres;
        millis[at] = roads[i].metres * 3600L / roads[i].speed;
    }
    free(roads);
}

static void answer(const char *a, const char *b, const long *weight, int show) {
    Slot *from = map_find(&numbers, (View){a, strlen(a)}), *to = map_find(&numbers, (View){b, strlen(b)});
    if (!from || !to) { printf("BadQuestion: '%s' is not on the map\n", from ? b : a); return; }
    long start = from->value, finish = to->value, *cost = must(malloc(name_count * sizeof *cost));
    int *by = must(malloc(name_count * sizeof *by)), *source = must(malloc(name_count * sizeof *source)), found = 0;
    for (size_t i = 0; i < name_count; i++) cost[i] = -1;
    Heap waiting = {0};
    cost[start] = 0;
    push(&waiting, (Item){0, start});
    while (waiting.used) {
        Item now = pop(&waiting);
        if (now.place == finish) { found = 1; break; }
        if (now.cost > cost[now.place]) continue;
        for (int road = first[now.place]; road < first[now.place + 1]; road++) {
            int next = goes_to[road];
            long total = now.cost + weight[road];
            if (cost[next] == -1 || total < cost[next]) {
                cost[next] = total;
                by[next] = road;
                source[next] = (int)now.place;
                push(&waiting, (Item){total, next});
            }
        }
    }
    if (!found) printf("%s to %s: no way\n", a, b);
    else {
        long far = 0, time = 0;
        size_t count = 0, cap = 0;
        int *way = NULL;
        for (long p = finish; ; p = source[p]) {
            PUSH(way, count, cap, (int)p);
            if (p == start) break;
            far += metres[by[p]];
            time += millis[by[p]];
        }
        time /= 1000;
        printf("%s to %s: %ld.%03ld km, %ld:%02ld:%02ld, %zu places\n", a, b, far / 1000, far % 1000, time / 3600, time / 60 % 60, time % 60, count);
        if (show) while (count) printf("  %s\n", names[way[--count]]);
        free(way);
    }
    free(cost); free(by); free(source); free(waiting.at);
}

int main(int argc, char **argv) {
    int at = 1, quickest = argc > 1 && !strcmp(argv[1], "--quickest");
    at += quickest;
    if (argc != at + 1 && argc != at + 3) { fputs("usage: ref [--quickest] map [from to]\n", stderr); return 2; }
    read_map(argv[at]);
    if (argc == at + 3) answer(argv[at + 1], argv[at + 2], quickest ? millis : metres, 1);
    else {
        char *line = NULL, *save = NULL;
        size_t cap = 0;
        while (getline(&line, &cap, stdin) > 0) {
            char *a = strtok_r(line, " \r\n", &save), *b = a ? strtok_r(NULL, " \r\n", &save) : NULL;
            if (b) answer(a, b, quickest ? millis : metres, 0);
        }
        free(line);
    }
    free(names); free(first); free(goes_to); free(metres); free(millis); map_free(&numbers);
}
