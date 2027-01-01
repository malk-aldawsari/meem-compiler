/* The same arena in C: a pool of units with an age for each place, as a C programmer who cares would keep them. */
#include "ref.h"

typedef enum { PLAYER, HUNTER, ARCHER, NEST } Kind;
typedef struct { int place, age; } Handle;              /* place -1 is none */
typedef struct {
    char *name;
    Kind kind;
    long x, y, health, ready_at, kills;
    Handle target, *brood;
    size_t brood_count, brood_cap;
    int age;                                            /* odd while it lives */
} Unit;
typedef struct { long x, y, damage; Handle target, sender; } Shot;

static Unit *units;
static Handle *order;
static Shot *shots;
static int *empty;
static size_t unit_count, unit_cap, order_count, order_cap, shot_count, shot_cap, empty_count, empty_cap;
static long width, height, now, born, fallen, lost;
static int told;

static Unit *find(Handle h) { return h.place >= 0 && units[h.place].age == h.age ? &units[h.place] : NULL; }
static long larger(long a, long b) { return a > b ? a : b; }
static long distance(const Unit *a, const Unit *b) { return larger(labs(a->x - b->x), labs(a->y - b->y)); }
static long toward(long at, long goal, long most) { long d = goal - at; return d > most ? most : d < -most ? -most : d; }

static Handle add_unit(char *name, Kind kind, long x, long y, long health) {
    int place;
    if (empty_count) place = empty[--empty_count];
    else { place = (int)unit_count; PUSH(units, unit_count, unit_cap, (Unit){0}); }
    units[place] = (Unit){.name = name, .kind = kind, .x = x, .y = y, .health = health, .target = {-1, 0}, .age = units[place].age + 1};
    Handle h = {place, units[place].age};
    PUSH(order, order_count, order_cap, h);
    born++;
    return h;
}

static size_t keep_living(Handle *handles, size_t count) {
    size_t kept = 0;
    for (size_t i = 0; i < count; i++) if (find(handles[i])) handles[kept++] = handles[i];
    return kept;
}

static Handle find_target(Unit *me) {
    if (find(me->target)) return me->target;
    Handle best = {-1, 0};
    long best_distance = width + height;
    for (size_t i = 0; i < order_count; i++) {
        const Unit *u = find(order[i]);
        if (!u || (u->kind == PLAYER) == (me->kind == PLAYER)) continue;
        long d = distance(me, u);
        if (d < best_distance) { best_distance = d; best = order[i]; }
    }
    return me->target = best;
}

static void strike(Handle target, Handle sender, long damage) {
    Unit *to = find(target), *by = find(sender);
    if (!to) return;
    to->health -= damage;
    if (to->health > 0) {
        if (by) to->target = sender;
        return;
    }
    if (by) { by->kills++; by->health++; }
    if (told) printf("%ld %s falls to %s\n", now, to->name, by ? by->name : "one who is gone");
    for (size_t i = 0; i < to->brood_count; i++) {
        Unit *child = find(to->brood[i]);
        if (child) child->ready_at = now + 3;
    }
    free(to->brood);
    free(to->name);
    to->brood = NULL;
    to->name = NULL;
    to->age++;
    PUSH(empty, empty_count, empty_cap, target.place);
    fallen++;
}

static void send_hunter(int place) {
    units[place].brood_count = keep_living(units[place].brood, units[place].brood_count);
    if (units[place].brood_count < 4) {
        char *name = must(malloc(strlen(units[place].name) + 24));
        sprintf(name, "%s-%ld", units[place].name, born);
        Handle child = add_unit(name, HUNTER, units[place].x, units[place].y, 6);       /* may move 'units' */
        Unit *me = &units[place];
        PUSH(me->brood, me->brood_count, me->brood_cap, child);
        if (told) printf("%ld %s comes out\n", now, name);
    }
    units[place].ready_at = now + 10;
}

static void act(Handle handle) {
    static const long reach[] = {12, 1, 8}, rest[] = {3, 0, 5}, damage[] = {4, 2, 3};
    Unit *me = find(handle);
    if (!me || me->ready_at > now) return;
    if (me->kind == NEST) { send_hunter(handle.place); return; }
    Handle target = find_target(me);
    const Unit *to = find(target);
    if (!to) return;
    if (distance(me, to) > reach[me->kind]) {
        me->x += toward(me->x, to->x, 1);
        me->y += toward(me->y, to->y, 1);
    } else if (me->kind == HUNTER) strike(target, handle, damage[HUNTER]);
    else {
        PUSH(shots, shot_count, shot_cap, ((Shot){me->x, me->y, damage[me->kind], target, handle}));
        me->ready_at = now + rest[me->kind];
    }
}

static void move_shots(void) {
    size_t kept = 0;
    for (size_t i = 0; i < shot_count; i++) {
        Shot s = shots[i];
        const Unit *to = find(s.target);
        if (!to) { lost++; continue; }
        s.x += toward(s.x, to->x, 2);
        s.y += toward(s.y, to->y, 2);
        if (s.x == to->x && s.y == to->y) strike(s.target, s.sender, s.damage);
        else shots[kept++] = s;
    }
    shot_count = kept;
}

static long side(int players) {
    long n = 0;
    for (size_t i = 0; i < order_count; i++) n += (units[order[i].place].kind == PLAYER) == players;
    return n;
}

int main(int argc, char **argv) {
    static const char *kinds[] = {"player", "hunter", "archer", "nest"};
    told = !(argc > 1 && !strcmp(argv[1], "--end"));
    int at = told ? 1 : 2;
    FILE *f = at < argc ? fopen(argv[at], "r") : NULL;
    if (!f) { perror("ref"); return 1; }
    long times = argc > at + 1 ? atol(argv[at + 1]) : 200;
    char *line = NULL, kind[16], name[256];
    size_t cap = 0;
    while (getline(&line, &cap, f) > 0) {
        long x, y, health;
        if (line[0] == '#' || line[0] == '\n') continue;
        if (!width) { if (sscanf(line, "arena %ld %ld", &width, &height) != 2) return 1; continue; }
        if (sscanf(line, "%15s %255s %ld %ld %ld", kind, name, &x, &y, &health) != 5) { fputs("a bad line\n", stderr); return 1; }
        int k = 0;
        while (k < 4 && strcmp(kind, kinds[k])) k++;
        if (k == 4) { fputs("a bad kind\n", stderr); return 1; }
        add_unit(must(strdup(name)), (Kind)k, x, y, health);
    }
    free(line);
    fclose(f);
    while (now < times && side(1) && side(0)) {
        now++;
        size_t count = order_count;
        for (size_t i = 0; i < count; i++) act(order[i]);
        move_shots();
        order_count = keep_living(order, order_count);
    }
    printf("time %ld: %ld players and %ld enemies\nborn %ld, fallen %ld, shots lost %ld, flying %zu\n    health     kills  unit\n", now, side(1), side(0), born, fallen, lost, shot_count);
    for (size_t i = 0; i < order_count; i++) { const Unit *u = &units[order[i].place]; printf("%10ld%10ld  %s\n", u->health, u->kills, u->name); }
    for (size_t i = 0; i < unit_count; i++) { free(units[i].name); free(units[i].brood); }
    free(units); free(order); free(shots); free(empty);
}
