/* The same tree in C with pointers: a node points to its parent, its first child and its brothers, and one hash table
   finds a child by its parent and its name. A removed branch waits until its step is forgotten, and is freed then. */
#include "ref.h"
#include <stdarg.h>

typedef struct Node Node;
struct Node { char *name; Node *parent, *first, *next, *previous, *same_hash; long total; unsigned hash; int folder; };
typedef enum { ADDED, REMOVED, MOVED, RESIZED } What;
typedef struct { What what; Node *node, *parent, *to; char *name, *to_name; long before, after; } Step;

enum { MOST_STEPS = 10000 };
static Node root = {.name = "", .folder = 1};
static Node **table;
static size_t table_size, node_count;
static Step done[MOST_STEPS + 1], *undone;                      /* 'done' goes round */
static size_t done_first, done_count, undone_count, undone_cap;
static char reason[4096];

static int refuse(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vsnprintf(reason, sizeof reason, format, args);
    va_end(args);
    return 0;
}

static unsigned hash_of(const Node *parent, const char *name, size_t len) {
    uint64_t h = 1469598103934665603u ^ ((uintptr_t)parent >> 4);
    for (size_t i = 0; i < len; i++) h = (h ^ (unsigned char)name[i]) * 1099511628211u;
    return (unsigned)(h ^ (h >> 32));
}

static Node *child(const Node *parent, const char *name, size_t len) {
    if (!table_size) return NULL;
    for (Node *n = table[hash_of(parent, name, len) & (table_size - 1)]; n; n = n->same_hash)
        if (n->parent == parent && !strncmp(n->name, name, len) && !n->name[len]) return n;
    return NULL;
}

static void grow_table(void) {
    size_t size = table_size ? table_size * 2 : 1024;
    Node **bigger = must(calloc(size, sizeof *bigger));
    for (size_t i = 0; i < table_size; i++)
        for (Node *n = table[i], *after; n; n = after) {
            after = n->same_hash;
            n->same_hash = bigger[n->hash & (size - 1)];
            bigger[n->hash & (size - 1)] = n;
        }
    free(table);
    table = bigger;
    table_size = size;
}

static void add_total(Node *n, long amount) { for (; n; n = n->parent) n->total += amount; }

static void link_child(Node *n, Node *parent) {
    if (++node_count > table_size) grow_table();
    n->parent = parent;
    n->hash = hash_of(parent, n->name, strlen(n->name));
    n->same_hash = table[n->hash & (table_size - 1)];
    table[n->hash & (table_size - 1)] = n;
    n->previous = NULL;
    n->next = parent->first;
    if (n->next) n->next->previous = n;
    parent->first = n;
}

static void hang(Node *n, Node *parent, const char *name) {
    if (n->name != name) { char *kept = must(strdup(name)); free(n->name); n->name = kept; }
    link_child(n, parent);
    add_total(parent, n->total);
}

static void unlink_hash(Node *n) {
    Node **at = &table[n->hash & (table_size - 1)];
    while (*at != n) at = &(*at)->same_hash;
    *at = n->same_hash;
    node_count--;
}

static void cut(Node *n) {
    unlink_hash(n);
    if (n->previous) n->previous->next = n->next; else n->parent->first = n->next;
    if (n->next) n->next->previous = n->previous;
    add_total(n->parent, -n->total);
    n->parent = NULL;
}

static void bury(Node *n) {
    for (Node *c = n->first, *after; c; c = after) { after = c->next; unlink_hash(c); bury(c); }
    free(n->name);
    free(n);
}

static Node *new_node(const char *name, int folder, long total) {
    Node *n = must(calloc(1, sizeof *n));
    n->name = must(strdup(name));
    n->folder = folder;
    n->total = total;
    return n;
}

static Node *find_part(const char *path, size_t len) {
    Node *at = &root;
    for (const char *end = path + len; at; path++) {
        const char *slash = memchr(path, '/', end - path);
        size_t n = (slash ? slash : end) - path;
        at = child(at, path, n);
        path += n;
        if (!slash) break;
    }
    return at;
}

static Node *find(const char *path) {
    if (!strcmp(path, "/")) return &root;
    Node *n = find_part(path, strlen(path));
    if (!n) refuse("NotThere: %s", path);
    return n;
}

static Node *find_branch(const char *path) {
    Node *n = find(path);
    if (n == &root) { refuse("BadCommand: the root stays as it is"); return NULL; }
    return n;
}

static size_t path_of(const Node *n, char *out) {
    if (n == &root) return 0;
    size_t len = path_of(n->parent, out);
    if (len) out[len++] = '/';
    strcpy(out + len, n->name);
    return len + strlen(n->name);
}

static int check_place(const Node *parent, const char *name) {
    char path[4096] = "/";
    path_of(parent, path);
    if (!parent->folder) return refuse("NotAFolder: %s", path);
    if (!*name) return refuse("BadName: ''");
    if (child(parent, name, strlen(name))) return refuse("NameTaken: %s in %s", name, path);
    return 1;
}

static Node *find_place(const char *path, const char **name) {
    const char *slash = strrchr(path, '/');
    Node *parent = &root;
    *name = slash ? slash + 1 : path;
    if (slash && !(parent = find_part(path, slash - path))) { refuse("NotThere: %.*s", (int)(slash - path), path); return NULL; }
    return check_place(parent, *name) ? parent : NULL;
}

static int read_size(const char *text, long *size) {
    char *end;
    *size = strtol(text, &end, 10);
    return (*text && !*end && *size >= 0 && *size <= 1000000000000) || refuse("BadCommand: '%s' is not a size from 0 to 1000000000000", text);
}

static void forget(Step s, What owner) {
    if (s.what == owner) bury(s.node);
    free(s.name);
    free(s.to_name);
}

static void note(Step s) {
    while (undone_count) forget(undone[--undone_count], ADDED);
    if (done_count == MOST_STEPS) { forget(done[done_first], REMOVED); done_first = (done_first + 1) % MOST_STEPS; done_count--; }
    done[(done_first + done_count++) % MOST_STEPS] = s;
}

static void step_back(const Step *s) {
    switch (s->what) {
    case ADDED: cut(s->node); break;
    case REMOVED: hang(s->node, s->parent, s->name); break;
    case MOVED: cut(s->node); hang(s->node, s->parent, s->name); break;
    case RESIZED: add_total(s->node, s->before - s->after);
    }
}

static void step_again(const Step *s) {
    switch (s->what) {
    case ADDED: hang(s->node, s->parent, s->name); break;
    case REMOVED: cut(s->node); break;
    case MOVED: cut(s->node); hang(s->node, s->to, s->to_name); break;
    case RESIZED: add_total(s->node, s->after - s->before);
    }
}

static int add(Node *n, const char *path) {
    const char *name;
    Node *parent = find_place(path, &name);
    if (!parent) { bury(n); return 0; }
    hang(n, parent, name);
    note((Step){.what = ADDED, .node = n, .parent = parent, .name = must(strdup(name))});
    return 1;
}

static Node *twin_of(const Node *n) {
    Node *twin = new_node(n->name, n->folder, n->total);
    for (const Node *c = n->first; c; c = c->next) link_child(twin_of(c), twin);
    return twin;
}

static int by_name(const void *a, const void *b) { return strcmp((*(Node *const *)a)->name, (*(Node *const *)b)->name); }

static void show(const Node *n, int depth) {
    printf("%12ld  %*s%s%s\n", n->total, 2 * depth, "", n->name, n->folder ? "/" : "");
    size_t count = 0, cap = 0;
    Node **children = NULL;
    for (Node *c = n->first; c; c = c->next) PUSH(children, count, cap, c);
    if (count) qsort(children, count, sizeof *children, by_name);
    for (size_t i = 0; i < count; i++) show(children[i], depth + 1);
    free(children);
}

static int command(char **w, int n) {
    long size;
    Node *node, *parent;
    const char *name;
    if (n == 2 && !strcmp(w[0], "folder")) return add(new_node("", 1, 0), w[1]);
    if (n == 3 && !strcmp(w[0], "file")) return read_size(w[2], &size) && add(new_node("", 0, size), w[1]);
    if (n == 3 && !strcmp(w[0], "size")) {
        if (!(node = find_branch(w[1])) || !read_size(w[2], &size)) return 0;
        if (node->folder) return refuse("BadCommand: a folder has the size of what is in it");
        note((Step){.what = RESIZED, .node = node, .before = node->total, .after = size});
        add_total(node, size - node->total);
        return 1;
    }
    if (n == 2 && !strcmp(w[0], "remove")) {
        if (!(node = find_branch(w[1]))) return 0;
        Step s = {.what = REMOVED, .node = node, .parent = node->parent, .name = must(strdup(node->name))};
        cut(node);
        note(s);
        return 1;
    }
    if (n == 3 && !strcmp(w[0], "move")) {
        if (!(node = find_branch(w[1])) || !(parent = find_place(w[2], &name))) return 0;
        for (Node *at = parent; at; at = at->parent) if (at == node) return refuse("IntoItself: %s to %s", w[1], w[2]);
        Step s = {.what = MOVED, .node = node, .parent = node->parent, .name = must(strdup(node->name)), .to = parent, .to_name = must(strdup(name))};
        cut(node);
        hang(node, parent, name);
        note(s);
        return 1;
    }
    if (n == 3 && !strcmp(w[0], "copy")) return (node = find(w[1])) && find_place(w[2], &name) && add(twin_of(node), w[2]);
    if (n == 1 && !strcmp(w[0], "undo")) {
        if (!done_count) return refuse("NothingToDo");
        Step s = done[(done_first + --done_count) % MOST_STEPS];
        step_back(&s);
        PUSH(undone, undone_count, undone_cap, s);
        return 1;
    }
    if (n == 1 && !strcmp(w[0], "redo")) {
        if (!undone_count) return refuse("NothingToDo");
        Step s = undone[--undone_count];
        step_again(&s);
        done[(done_first + done_count++) % MOST_STEPS] = s;
        return 1;
    }
    if (n == 2 && !strcmp(w[0], "show")) return (node = find(w[1])) && (show(node, 0), 1);
    if (n == 2 && !strcmp(w[0], "total")) return (node = find(w[1])) && printf("%ld\n", node->total);
    return refuse("BadCommand: '%s'", w[0]);
}

static void add_with_folders(char *path, long size) {
    Node *at = &root;
    for (char *slash; (slash = strchr(path, '/')); path = slash + 1) {
        *slash = 0;
        Node *next = child(at, path, strlen(path));
        if (!next) { next = new_node(path, 1, 0); hang(next, at, next->name); }
        at = next;
    }
    if (!check_place(at, path)) { fprintf(stderr, "%s\n", reason); exit(1); }
    Node *n = new_node(path, 0, size);
    hang(n, at, n->name);
}

int main(int argc, char **argv) {
    char *line = NULL;
    size_t cap = 0;
    long number = 0, refused = 0;
    if (argc > 1) {
        FILE *f = fopen(argv[1], "r");
        if (!f) { perror(argv[1]); return 1; }
        while (getline(&line, &cap, f) > 0) {
            char *path, *save = NULL;
            long size = strtol(line, &path, 10);
            path = strtok_r(path, " \r\n", &save);
            if (line[0] != '#' && path) add_with_folders(path, size);
        }
        fclose(f);
    }
    while (getline(&line, &cap, stdin) > 0) {
        char *w[4], *save = NULL;
        int n = 0;
        number++;
        for (char *p = strtok_r(line, " \r\n", &save); p && n < 4; p = strtok_r(NULL, " \r\n", &save)) w[n++] = p;
        if (!n || w[0][0] == '#') continue;
        if (!command(w, n)) { refused++; printf("line %ld: refused: %s\n", number, reason); }
    }
    free(line);
    while (undone_count) forget(undone[--undone_count], ADDED);
    for (size_t i = 0; i < done_count; i++) forget(done[(done_first + i) % MOST_STEPS], REMOVED);
    for (Node *c = root.first, *after; c; c = after) { after = c->next; unlink_hash(c); bury(c); }
    free(undone);
    free(table);
    return refused > 0;
}
