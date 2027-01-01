/* The same log and commands in C. A deleted key stays in the table with no value. */
#include "ref.h"

typedef struct { char *at; size_t len, cap; } Buffer;

static void put(Buffer *b, const char *s, size_t n) {
    if (b->len + n > b->cap) b->at = must(realloc(b->at, b->cap = (b->len + n) * 2));
    memcpy(b->at + b->len, s, n);
    b->len += n;
}

static void put_escaped(Buffer *b, View v) {
    for (size_t i = 0; i < v.len; i++) {
        const char *e = v.at[i] == '\\' ? "\\\\" : v.at[i] == '\n' ? "\\n" : v.at[i] == '\t' ? "\\t" : v.at[i] == '\r' ? "\\r" : NULL;
        if (e) put(b, e, 2); else put(b, &v.at[i], 1);
    }
}

static View unescape(View v) {      /* in place: it only gets shorter */
    char *out = (char *)v.at;
    for (size_t i = 0; i < v.len; i++) {
        char c = v.at[i];
        if (c == '\\' && i + 1 < v.len) { c = v.at[++i]; c = c == 'n' ? '\n' : c == 't' ? '\t' : c == 'r' ? '\r' : c; }
        *out++ = c;
    }
    return (View){v.at, out - v.at};
}

static Map index_;
static char **values;
static size_t used, cap;

static char *copy(View v) {
    char *s = must(malloc(v.len + 1));
    memcpy(s, v.at, v.len);
    s[v.len] = 0;
    return s;
}

static char **find(View key) { Slot *s = map_find(&index_, key); return s ? &values[s->value] : NULL; }

static void set(View key, View value) {
    Slot *s = map_put(&index_, key, (long)used);
    if (s->value == (long)used) PUSH(values, used, cap, NULL);
    free(values[s->value]);
    values[s->value] = copy(value);
}

static void append(FILE *log, Buffer *b) { fprintf(log, "%u ", crc32_update(0, b->at, b->len)); fwrite(b->at, 1, b->len, log); fputc('\n', log); }

static View until(View *rest, char stop) {
    const char *p = memchr(rest->at, stop, rest->len);
    View first = {rest->at, p ? (size_t)(p - rest->at) : rest->len};
    *rest = p ? (View){p + 1, rest->at + rest->len - p - 1} : (View){rest->at + rest->len, 0};
    return first;
}

static int is(View v, const char *s) { return v.len == strlen(s) && !memcmp(v.at, s, v.len); }

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    char path[4096], *line = NULL;
    size_t line_cap = 0;
    ssize_t n;
    snprintf(path, sizeof path, "%s/00000001.log", argv[1]);
    FILE *f = fopen(path, "r");
    if (!f) { perror(path); return 1; }
    while ((n = getline(&line, &line_cap, f)) > 0) {
        View body = {line, n - 1}, sum = until(&body, ' ');
        if (body.len < 2 || strtoul(sum.at, NULL, 10) != crc32_update(0, body.at, body.len)) { fputs("damaged\n", stderr); return 1; }
        View rest = {body.at + 2, body.len - 2};
        if (body.at[0] == 'S') { View key = until(&rest, '\t'); set(unescape(key), unescape(rest)); }
        else if (body.at[0] == 'D') { char **v = find(unescape(rest)); if (v) { free(*v); *v = NULL; } }
    }
    fclose(f);
    FILE *log = fopen(path, "a");
    if (!log) { perror(path); return 1; }
    Buffer b = {0};
    while ((n = getline(&line, &line_cap, stdin)) > 0) {
        View rest = {line, line[n - 1] == '\n' ? n - 1 : n}, command = until(&rest, ' '), all = rest, key = until(&rest, ' ');
        b.len = 0;
        char **v;
        if (is(command, "set")) {
            put(&b, "S ", 2); put_escaped(&b, key); put(&b, "\t", 1); put_escaped(&b, rest);
            append(log, &b);
            set(key, rest);
        } else if (is(command, "get")) {
            v = find(key);
            if (v && *v) { fputs("= ", stdout); puts(*v); } else puts("- no such key");
        } else if (is(command, "delete")) {
            v = find(key);
            if (v && *v) { put(&b, "D ", 2); put_escaped(&b, key); append(log, &b); free(*v); *v = NULL; }
        } else if (is(command, "flush")) {
            if (fflush(log)) return 1;
            printf("flushed %.*s\n", (int)all.len, all.at);
        }
    }
    if (fclose(log)) return 1;
    for (size_t i = 0; i < used; i++) free(values[i]);
    free(values); map_free(&index_); free(b.at); free(line);
}
