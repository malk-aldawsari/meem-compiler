/* The same transactions in C, with an undo list and one line for each in the journal. */
#include "ref.h"
#include <stdarg.h>

enum { MOST_WORDS = 256 };
static const long most = 1000000000000;

typedef struct { char *item; long quantity; } Line;
typedef struct { char *location; Line *lines; int count, state; } Order;       /* 0 open, 1 shipped, 2 cancelled; -1 was rolled back */
typedef enum { AMOUNT, NEW_ORDER, REOPEN } What;
typedef struct { What what; long at, before; } Undo;

static Map places, ids;
static long *amounts;
static Order *orders;
static Undo *undo;
static size_t place_count, place_cap, order_count, order_cap, undo_count, undo_cap;
static char reason[1024];

static int refuse(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vsnprintf(reason, sizeof reason, format, args);
    va_end(args);
    return 0;
}

static long place_of(const char *location, const char *item) {
    char key[1024];
    int n = snprintf(key, sizeof key, "%s %s", location, item);
    Slot *s = map_put(&places, (View){key, (size_t)n}, (long)place_count);
    if (s->value == (long)place_count) PUSH(amounts, place_count, place_cap, 0);
    return s->value;
}

static void set_amount(long place, long value) {
    PUSH(undo, undo_count, undo_cap, ((Undo){AMOUNT, place, amounts[place]}));
    amounts[place] = value;
}

static int add(const char *location, const char *item, long n) {
    long p = place_of(location, item);
    if (amounts[p] + n > most) return refuse("TooMany: %s at %s", item, location);
    set_amount(p, amounts[p] + n);
    return 1;
}

static int take(const char *location, const char *item, long n) {
    long p = place_of(location, item);
    if (n > amounts[p]) return refuse("NotEnough: %s at %s: %ld wanted, %ld there", item, location, n, amounts[p]);
    set_amount(p, amounts[p] - n);
    return 1;
}

static void free_order(Order *o) {
    for (int i = 0; i < o->count; i++) free(o->lines[i].item);
    free(o->lines);
    free(o->location);
}

static int read_lines(char **words, int count, int start, Line *lines) {
    if (count - start < 2 || (count - start) % 2) return refuse("BadCommand: '%s' ends with items and their quantities", words[0]);
    int n = 0;
    for (int i = start; i < count; i += 2) {
        char *end;
        long q = strtol(words[i + 1], &end, 10);
        if (*end || q < 1 || q > most) return refuse("BadCommand: '%s' is not a quantity", words[i + 1]);
        lines[n++] = (Line){words[i], q};
    }
    return n;
}

static int make_order(const char *id, const char *location, Line *lines, int n) {
    Slot *s = map_find(&ids, (View){id, strlen(id)});
    if (s && orders[s->value].state >= 0) return refuse("OrderExists: %s", id);
    for (int i = 0; i < n; i++) if (!take(location, lines[i].item, lines[i].quantity)) return 0;
    Order o = {must(strdup(location)), must(malloc(n * sizeof(Line))), n, 0};
    for (int i = 0; i < n; i++) o.lines[i] = (Line){must(strdup(lines[i].item)), lines[i].quantity};
    s = map_put(&ids, (View){id, strlen(id)}, (long)order_count);
    s->value = (long)order_count;
    PUSH(orders, order_count, order_cap, o);
    PUSH(undo, undo_count, undo_cap, ((Undo){NEW_ORDER, s->value, 0}));
    return 1;
}

static int close_order(const char *id, int state) {
    static const char *names[] = {"open", "shipped", "cancelled"};
    Slot *s = map_find(&ids, (View){id, strlen(id)});
    if (!s || orders[s->value].state < 0) return refuse("NoSuchOrder: %s", id);
    Order *o = &orders[s->value];
    if (o->state) return refuse("OrderClosed: %s is %s", id, names[o->state]);
    o->state = state;
    PUSH(undo, undo_count, undo_cap, ((Undo){REOPEN, s->value, 0}));
    if (state == 2) for (int i = 0; i < o->count; i++) if (!add(o->location, o->lines[i].item, o->lines[i].quantity)) return 0;
    return 1;
}

static int execute(char *text) {
    char *words[MOST_WORDS];
    Line lines[MOST_WORDS / 2];
    int count = 0, n;
    for (char *p = text; p; ) {
        if (count == MOST_WORDS) return refuse("BadCommand: too long");
        words[count++] = p;
        p = strchr(p, ' ');
        if (p) *p++ = 0;
        if (!*words[count - 1]) return refuse("BadCommand: one space is wanted between two words");
    }
    if (!strcmp(words[0], "receive")) {
        if (!(n = read_lines(words, count, 2, lines))) return 0;
        for (int i = 0; i < n; i++) if (!add(words[1], lines[i].item, lines[i].quantity)) return 0;
        return 1;
    }
    if (!strcmp(words[0], "transfer")) {
        if (!(n = read_lines(words, count, 3, lines))) return 0;
        for (int i = 0; i < n; i++)
            if (!take(words[1], lines[i].item, lines[i].quantity) || !add(words[2], lines[i].item, lines[i].quantity)) return 0;
        return 1;
    }
    if (!strcmp(words[0], "order")) return (n = read_lines(words, count, 3, lines)) ? make_order(words[1], words[2], lines, n) : 0;
    int ship = !strcmp(words[0], "ship");
    if (!ship && strcmp(words[0], "cancel")) return refuse("BadCommand: '%s' is not a command", words[0]);
    if (count != 2) return refuse("BadCommand: '%s' takes one order", words[0]);
    return close_order(words[1], ship ? 1 : 2);
}

static void roll_back(void) {
    while (undo_count) {
        Undo u = undo[--undo_count];
        if (u.what == AMOUNT) amounts[u.at] = u.before;
        else if (u.what == NEW_ORDER) orders[u.at].state = -1;
        else orders[u.at].state = 0;
    }
}

int main(int argc, char **argv) {
    FILE *journal = argc == 3 ? fopen(argv[2], "a") : NULL;
    if (!journal) { perror("ref"); return 1; }
    char *line = NULL, *done = NULL;
    size_t cap = 0, done_len = 0, done_cap = 0;
    ssize_t n;
    long number = 0, refused = 0;
    int inside = 0, failed = 0;
    while ((n = getline(&line, &cap, stdin)) > 0) {
        number++;
        if (line[n - 1] == '\n') line[--n] = 0;
        if (!strcmp(line, "begin")) inside = 1;
        else if (!strcmp(line, "commit")) inside = 0;
        else if (!failed) {
            if (done_len + n + 2 > done_cap) done = must(realloc(done, done_cap = (done_len + n + 2) * 2));
            if (done_len) done[done_len++] = ';';
            memcpy(done + done_len, line, n);
            done_len += n;
            if (!execute(line)) {
                roll_back();
                failed = 1;
                done_len = 0;
                refused++;
                printf("line %ld: refused: %s\n", number, reason);
            }
        }
        if (!inside) {
            undo_count = 0;
            if (done_len) {
                fprintf(journal, "%u ", crc32_update(0, done, done_len));
                done[done_len++] = '\n';
                fwrite(done, 1, done_len, journal);
                if (fflush(journal)) { perror("journal"); return 1; }
                printf("line %ld: done\n", number);
            }
            failed = 0;
            done_len = 0;
        }
    }
    fclose(journal);
    for (size_t i = 0; i < order_count; i++) free_order(&orders[i]);
    free(orders); free(amounts); free(undo); free(line); free(done); map_free(&places); map_free(&ids);
    return refused > 0;
}
