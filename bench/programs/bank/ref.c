/* The same in C: accounts in an array, found by name in a map, and a journal of what each change was. An event is small:
   the place of the account and its state before and after. It trusts its input. */
#include "ref.h"

typedef struct { char unit[8]; long balance; int there; } State;
typedef struct { char *name; State now; } Account;
typedef struct { int is_rate; size_t place; State before, after; long rate_before, rate_after; } Event;
typedef struct { Event *events; size_t count, cap; } Group;

static Account *accounts; static size_t account_count, account_cap;
static Map places, rates;
static Group *done, *undone, open_group; static size_t done_count, done_cap, undone_count, undone_cap;
static Slot **rate_slots; static size_t rate_count, rate_cap;

static char why[200] = "BadOrder";         /* the reasons that the big day meets are written as the other program writes them */
#define REFUSE(...) return snprintf(why, sizeof why, __VA_ARGS__), 0

static long scaled(const char *s, int places_wanted) {
    long x = 0;
    for (; *s && *s != '.'; s++) x = x * 10 + *s - '0';
    if (*s == '.') s++;
    for (int i = 0; i < places_wanted; i++) x = x * 10 + (*s ? *s++ - '0' : 0);
    return x;
}
static void note(Event e) { PUSH(open_group.events, open_group.count, open_group.cap, e); }
static void set(size_t place, State s) { note((Event){.place = place, .before = accounts[place].now, .after = s}); accounts[place].now = s; }
static Account *find(const char *name) { Slot *s = map_find(&places, (View){name, strlen(name)}); return s && accounts[s->value].now.there ? &accounts[s->value] : NULL; }
static void forget(void) { while (undone_count) free(undone[--undone_count].events); }
static void back(const Group *g) { for (size_t i = g->count; i-- > 0;) { const Event *e = &g->events[i]; if (e->is_rate) rate_slots[e->place]->value = e->rate_before; else accounts[e->place].now = e->before; } }
static void again(const Group *g) { for (size_t i = 0; i < g->count; i++) { const Event *e = &g->events[i]; if (e->is_rate) rate_slots[e->place]->value = e->rate_after; else accounts[e->place].now = e->after; } }
static void show(const Account *a) { printf("%s %ld.%02ld %s\n", a->name, a->now.balance / 100, a->now.balance % 100, a->now.unit); }
static int by_name(const void *a, const void *b) { return strcmp((*(Account *const *)a)->name, (*(Account *const *)b)->name); }

static int move(Account *a, Account *b, long amount) {
    if (!a || !b) REFUSE("NoAccount");
    if (a->now.balance < amount) REFUSE("Refused: '%s' holds only %ld.%02ld", a->name, a->now.balance / 100, a->now.balance % 100);
    if (a == b) REFUSE("Refused: from an account to itself");
    long got = amount;
    if (strcmp(a->now.unit, b->now.unit)) {
        char pair[20];
        int n = snprintf(pair, sizeof pair, "%s %s", a->now.unit, b->now.unit);
        Slot *s = map_find(&rates, (View){pair, (size_t)n});
        if (!s || !rate_slots[s->value]->value) REFUSE("Refused: no rate for %s", pair);
        got = (long)(((__int128)amount * rate_slots[s->value]->value + 500000) / 1000000);
    }
    if (!got) REFUSE("Refused: it would be nothing in %s, or too much", b->now.unit);
    if (b->now.balance + got > 100000000000000) REFUSE("Refused: '%s' would hold too much", b->name);
    State x = a->now, y = b->now;
    x.balance -= amount;
    y.balance += got;
    set(a - accounts, x);
    set(b - accounts, y);
    return 1;
}

int main(void) {
    char *line = NULL, *w[5];
    size_t cap = 0;
    int batch = 0, refused = 0;
    for (long number = 1; getline(&line, &cap, stdin) > 0; number++) {
        int n = 0, ok = 1;
        for (char *t = strtok(line, " \n"); t && n < 5; t = strtok(NULL, " \n")) w[n++] = t;
        if (!n || *w[0] == '#') continue;
        Account *a = n > 1 ? find(w[1]) : NULL;
        if (!strcmp(w[0], "move")) ok = move(a, find(w[2]), scaled(w[3], 2));
        else if (!strcmp(w[0], "deposit") || !strcmp(w[0], "withdraw")) {
            long x = scaled(w[2], 2) * (*w[0] == 'd' ? 1 : -1);
            ok = a && a->now.balance + x >= 0 && a->now.balance + x <= 100000000000000;
            if (!ok && a) snprintf(why, sizeof why, "Refused: '%s' holds only %ld.%02ld", a->name, a->now.balance / 100, a->now.balance % 100);
            if (ok) { State s = a->now; s.balance += x; set(a - accounts, s); }
        } else if (!strcmp(w[0], "open")) {
            ok = !a;
            if (ok) {
                Slot *s = map_put(&places, (View){w[1], strlen(w[1])}, (long)account_count);
                if ((size_t)s->value == account_count) PUSH(accounts, account_count, account_cap, ((Account){.name = must(strdup(w[1]))}));
                State new = {.there = 1};
                snprintf(new.unit, sizeof new.unit, "%s", w[2]);
                set((size_t)s->value, new);
            }
        } else if (!strcmp(w[0], "close")) { ok = a && !a->now.balance; if (ok) { State s = {0}; set(a - accounts, s); } }
        else if (!strcmp(w[0], "rate")) {
            char pair[40];
            int len = snprintf(pair, sizeof pair, "%s %s", w[1], w[2]);
            Slot *s = map_put(&rates, (View){pair, (size_t)len}, (long)rate_count);
            if ((size_t)s->value == rate_count) { Slot *held = must(calloc(1, sizeof *held)); PUSH(rate_slots, rate_count, rate_cap, held); }
            Slot *held = rate_slots[s->value];
            note((Event){.is_rate = 1, .place = (size_t)s->value, .rate_before = held->value, .rate_after = scaled(w[3], 6)});
            held->value = scaled(w[3], 6);
        } else if (!strcmp(w[0], "begin")) { ok = !batch; batch = 1; }
        else if (!strcmp(w[0], "commit")) { ok = batch; batch = 0; }
        else if (!strcmp(w[0], "cancel")) { ok = batch; if (ok) { batch = 0; back(&open_group); open_group.count = 0; } }
        else if (!strcmp(w[0], "undo")) { ok = !batch && done_count; if (!ok) snprintf(why, sizeof why, "Refused: there is nothing to undo, or a batch is open"); if (ok) { Group g = done[--done_count]; back(&g); PUSH(undone, undone_count, undone_cap, g); } }
        else if (!strcmp(w[0], "redo")) { ok = !batch && undone_count; if (!ok) snprintf(why, sizeof why, "Refused: there is nothing to redo, or a batch is open"); if (ok) { Group g = undone[--undone_count]; again(&g); PUSH(done, done_count, done_cap, g); } }
        else if (!strcmp(w[0], "show")) { ok = a != NULL; if (ok) show(a); }
        else if (!strcmp(w[0], "report")) {
            Account **all = must(malloc((account_count + 1) * sizeof *all));
            size_t count = 0;
            for (size_t i = 0; i < account_count; i++) if (accounts[i].now.there) all[count++] = &accounts[i];
            qsort(all, count, sizeof *all, by_name);
            for (size_t i = 0; i < count; i++) show(all[i]);
            free(all);
        } else ok = 0;
        if (!ok) { printf("line %ld: refused: %s\n", number, why); refused = 1; }
        if (!batch && open_group.count) {
            Group g = {.events = must(malloc(open_group.count * sizeof(Event))), .count = open_group.count};
            memcpy(g.events, open_group.events, g.count * sizeof(Event));
            PUSH(done, done_count, done_cap, g);
            open_group.count = 0;
            forget();
        }
    }
    forget();
    while (done_count) free(done[--done_count].events);
    for (size_t i = 0; i < account_count; i++) free(accounts[i].name);
    for (size_t i = 0; i < rate_count; i++) free(rate_slots[i]);
    free(accounts); free(done); free(undone); free(open_group.events); free(rate_slots); free(line);
    map_free(&places); map_free(&rates);
    return refused;
}
