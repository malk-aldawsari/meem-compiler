/* The same algorithm in C, with the links of all tasks in one array. */
#include "ref.h"

typedef struct { long a, b, c; } Item;          /* ordered by a, then b, then c */
typedef struct { Item *at; size_t used, cap; } Heap;

static int before(const Item *x, const Item *y) {
    return x->a != y->a ? x->a < y->a : x->b != y->b ? x->b < y->b : x->c < y->c;
}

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

typedef struct { int number; char *before; } Line;
typedef struct { int from, to; } Link;

int main(int argc, char **argv) {
    FILE *f = argc > 1 ? fopen(argv[argc - 1], "r") : NULL;
    if (!f) { perror("ref"); return 1; }
    int workers = argc == 4 ? atoi(argv[2]) : 0;
    Map numbers = {0};
    char **names = NULL, *text = NULL;
    long *durations = NULL;
    Line *lines = NULL;
    size_t count = 0, dcount = 0, lcount = 0, ncap = 0, dcap = 0, lcap = 0, cap = 0, links = 0, links_cap = 0;
    Link *link = NULL;
    ssize_t n;
    while ((n = getline(&text, &cap, f)) > 0) {
        while (n > 0 && (text[n - 1] == '\n' || text[n - 1] == '\r' || text[n - 1] == ' ')) text[--n] = 0;
        if (n == 0 || text[0] == '#') continue;
        char *after = strstr(text, " after ");
        if (after) *after = 0;
        char *name = strchr(text, ' '), *duration = name ? strchr(++name, ' ') : NULL;
        if (!duration || strncmp(text, "task ", 5)) { fputs("a bad line\n", stderr); return 1; }
        *duration++ = 0;
        Slot *s = map_put(&numbers, (View){name, strlen(name)}, (long)count);
        if (s->value != (long)count) { fputs("a repeated name\n", stderr); return 1; }
        if (after) PUSH(lines, lcount, lcap, ((Line){(int)count, must(strdup(after + 7))}));
        PUSH(names, count, ncap, s->name);
        PUSH(durations, dcount, dcap, strtol(duration, NULL, 10));
    }
    fclose(f);
    int *needs = must(calloc(count + 1, sizeof *needs)), *first = must(calloc(count + 2, sizeof *first));
    for (size_t i = 0; i < lcount; i++) {
        char *save = NULL;
        for (char *p = strtok_r(lines[i].before, ", ", &save); p; p = strtok_r(NULL, ", ", &save)) {
            Slot *s = map_find(&numbers, (View){p, strlen(p)});
            if (!s) { fprintf(stderr, "no task %s\n", p); return 1; }
            PUSH(link, links, links_cap, ((Link){(int)s->value, lines[i].number}));
            needs[lines[i].number]++;
            first[s->value + 2]++;
        }
        free(lines[i].before);
    }
    for (size_t i = 1; i < count + 2; i++) first[i] += first[i - 1];
    int *next = must(malloc((links + 1) * sizeof *next));
    /* links are in file order of the waiting task, so each list keeps that order */
    for (size_t i = 0; i < links; i++) next[first[link[i].from + 1]++] = link[i].to;
    long *start = must(calloc(count + 1, sizeof *start)), *tail = must(malloc((count + 1) * sizeof *tail)), length = 0;
    int *waits = must(malloc((count + 1) * sizeof *waits)), *order = must(malloc((count + 1) * sizeof *order));
    size_t used = 0;
    memcpy(waits, needs, count * sizeof *waits);
    if (count) memcpy(tail, durations, count * sizeof *tail);
    for (size_t t = 0; t < count; t++) if (!waits[t]) order[used++] = (int)t;
    for (size_t i = 0; i < used; i++) {
        int t = order[i];
        long finish = start[t] + durations[t];
        if (finish > length) length = finish;
        for (int k = first[t]; k < first[t + 1]; k++) {
            if (start[next[k]] < finish) start[next[k]] = finish;
            if (--waits[next[k]] == 0) order[used++] = next[k];
        }
    }
    if (used < count) { fputs("a circle\n", stderr); return 1; }
    for (size_t i = used; i-- > 0;) {
        int t = order[i];
        for (int k = first[t]; k < first[t + 1]; k++) if (tail[t] < durations[t] + tail[next[k]]) tail[t] = durations[t] + tail[next[k]];
    }
    if (!workers) {
        printf("tasks: %zu\nshortest time: %ld\ncritical path: ", count, length);
        int at = -1, shown = 0;
        for (size_t i = 0; i < used && at < 0; i++) if (start[order[i]] == 0 && tail[order[i]] == length) at = order[i];
        while (at >= 0) {
            if (shown == 8) { fputs(" -> ...", stdout); break; }
            printf("%s%s", shown++ ? " -> " : "", names[at]);
            long end = start[at] + durations[at];
            int found = -1;
            for (int k = first[at]; k < first[at + 1] && found < 0; k++) if (start[next[k]] == end && length - end == tail[next[k]]) found = next[k];
            at = found;
        }
        puts("\n\n     start    finish     slack  task");
        for (size_t i = 0; i < used; i++) { int t = order[i]; printf("%10ld%10ld%10ld  %s\n", start[t], start[t] + durations[t], length - start[t] - tail[t], names[t]); }
    } else {
        Heap ready = {0}, free_workers = {0}, busy = {0};
        Item *turns = must(malloc((count + 1) * sizeof *turns));
        size_t turn_count = 0;
        long now = 0, end = 0;
        memcpy(waits, needs, count * sizeof *waits);
        for (size_t t = 0; t < count; t++) if (!waits[t]) push(&ready, (Item){-tail[t], (long)t, 0});
        for (int w = 1; w <= workers; w++) push(&free_workers, (Item){w, 0, 0});
        for (;;) {
            while (ready.used && free_workers.used) {
                long t = pop(&ready).b, w = pop(&free_workers).a;
                turns[turn_count++] = (Item){now, w, t};
                push(&busy, (Item){now + durations[t], w, t});
                if (end < now + durations[t]) end = now + durations[t];
            }
            if (!busy.used) break;
            Item done = pop(&busy);
            now = done.a;
            push(&free_workers, (Item){done.b, 0, 0});
            for (int k = first[done.c]; k < first[done.c + 1]; k++) if (--waits[next[k]] == 0) push(&ready, (Item){-tail[next[k]], next[k], 0});
        }
        printf("tasks: %zu\ntime: %ld\n\n     start    finish    worker  task\n", count, end);
        for (size_t i = 0; i < turn_count; i++) printf("%10ld%10ld%10ld  %s\n", turns[i].a, turns[i].a + durations[turns[i].c], turns[i].b, names[turns[i].c]);
        free(turns); free(ready.at); free(free_workers.at); free(busy.at);
    }
    free(names); free(durations); free(lines); free(link); free(needs); free(first); free(next); free(start); free(tail); free(waits); free(order); free(text); map_free(&numbers);
}
