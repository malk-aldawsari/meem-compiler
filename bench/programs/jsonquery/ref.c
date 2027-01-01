/* The same in C: a tree of values, each text and each list with its own memory. Members are a plain array: a C programmer
   would not make a hash table for five names. Numbers keep a pointer to their text in the file. */
#include "ref.h"
#include <errno.h>

typedef enum { NOTHING, NO, YES, WHOLE, REAL, TEXT, ITEMS, MEMBERS } Kind;
typedef struct Value Value;
struct Value {
    Kind kind;
    union { long whole; double real; char *text; Value *items; } as;
    size_t count, cap;              /* of a text, its bytes. Members: a name, a value, a name, a value... */
    const char *from;               /* of a number, its text */
};
typedef enum { MEMBER, ITEM, EVERY, WHERE } StepKind;
typedef struct Step Step;
struct Step { StepKind kind; Value name; long place; Step *path; size_t path_count; int op; Value wanted; };      /* op: 0 there, = ! < l > g */

static const char *file_at, *file_end;

static void fail(const char *why) { fprintf(stderr, "ref: %s\n", why); exit(1); }
static void skip_spaces(void) { while (file_at < file_end && strchr(" \n\t\r", *file_at) && *file_at) file_at++; }

static int hex4(void) {
    int code = 0;
    for (int i = 0; i < 4; i++) {
        const char *digits = "0123456789abcdef", *d = *file_at ? strchr(digits, *file_at | 32) : NULL;
        if (!d || (*file_at < '0')) fail("four digits are expected");
        code = code * 16 + (int)(d - digits);
        file_at++;
    }
    return code;
}

static size_t put_utf8(char *out, int c) {
    if (c < 0x80) { out[0] = (char)c; return 1; }
    if (c < 0x800) { out[0] = (char)(0xC0 | c >> 6); out[1] = (char)(0x80 | (c & 63)); return 2; }
    if (c < 0x10000) { out[0] = (char)(0xE0 | c >> 12); out[1] = (char)(0x80 | (c >> 6 & 63)); out[2] = (char)(0x80 | (c & 63)); return 3; }
    out[0] = (char)(0xF0 | c >> 18); out[1] = (char)(0x80 | (c >> 12 & 63)); out[2] = (char)(0x80 | (c >> 6 & 63)); out[3] = (char)(0x80 | (c & 63));
    return 4;
}

static Value read_text(void) {
    const char *end = ++file_at;
    while (*end != '"') {
        if ((unsigned char)*end < 32) fail("a text does not end");
        end += *end == '\\' ? 2 : 1;
        if (end >= file_end) fail("a text does not end");
    }
    Value v = {.kind = TEXT, .as.text = must(malloc(end - file_at + 1))};
    while (*file_at != '"') {
        if (*file_at != '\\') { v.as.text[v.count++] = *file_at++; continue; }
        const char *letters = "\"\\/bfnrt", *means = "\"\\/\b\f\n\r\t", *l = strchr(letters, file_at[1]);
        file_at += 2;
        if (file_at[-1] == 'u') {
            int code = hex4();
            if (code >= 0xD800 && code < 0xDC00 && file_at[0] == '\\' && file_at[1] == 'u') { file_at += 2; code = 0x10000 + ((code - 0xD800) << 10) + hex4() - 0xDC00; }
            v.count += put_utf8(v.as.text + v.count, code);
        } else if (l) v.as.text[v.count++] = means[l - letters];
        else fail("no such letter");
    }
    file_at++;
    v.as.text[v.count] = 0;
    return v;
}

static Value read_value(void);

static void add(Value *list, Value v) { PUSH(list->as.items, list->count, list->cap, v); }

static Value read_group(Kind kind, char close) {
    Value group = {.kind = kind};
    file_at++;
    skip_spaces();
    if (*file_at == close) { file_at++; return group; }
    for (;;) {
        skip_spaces();
        size_t same = group.count;
        if (kind == MEMBERS) {
            if (*file_at != '"') fail("a name is expected");
            Value name = read_text();
            for (size_t i = 0; i < group.count; i += 2) if (group.as.items[i].count == name.count && !memcmp(group.as.items[i].as.text, name.as.text, name.count)) same = i;
            if (same < group.count) free(name.as.text); else add(&group, name);
            skip_spaces();
            if (*file_at++ != ':') fail("':' is expected");
        }
        Value v = read_value();
        if (kind == MEMBERS && same + 1 < group.count) group.as.items[same + 1] = v; else add(&group, v);
        skip_spaces();
        if (*file_at == close) { file_at++; return group; }
        if (*file_at++ != ',') fail("',' is expected");
    }
}

static Value read_value(void) {
    static const struct { const char *word; Kind kind; } words[] = {{"null", NOTHING}, {"true", YES}, {"false", NO}};
    skip_spaces();
    if (*file_at == '"') return read_text();
    if (*file_at == '[') return read_group(ITEMS, ']');
    if (*file_at == '{') return read_group(MEMBERS, '}');
    for (int i = 0; i < 3; i++) if (!strncmp(file_at, words[i].word, strlen(words[i].word))) { file_at += strlen(words[i].word); return (Value){.kind = words[i].kind}; }
    Value v = {.kind = WHOLE, .from = file_at};
    const char *digits = file_at + (*file_at == '-');
    if (*digits < '0' || *digits > '9') fail("a value is expected");
    v.count = strspn(file_at, "-+.0123456789eE");
    char *end;
    errno = 0;
    v.as.whole = strtol(file_at, &end, 10);
    if (end != file_at + v.count || errno || (v.as.whole == 0 && *file_at == '-')) { v.kind = REAL; v.as.real = strtod(file_at, &end); }
    if (end != file_at + v.count) fail("a bad number");
    file_at = end;
    return v;
}

static void free_value(Value *v) {
    if (v->kind == TEXT) free(v->as.text);
    if (v->kind < ITEMS) return;
    for (size_t i = 0; i < v->count; i++) free_value(&v->as.items[i]);
    free(v->as.items);
}

static void write_value(const Value *v) {
    static const char *words[] = {"null", "false", "true"};
    switch (v->kind) {
    case NOTHING: case NO: case YES: fputs(words[v->kind], stdout); break;
    case WHOLE: printf("%ld", v->as.whole); break;
    case REAL: fwrite(v->from, 1, v->count, stdout); break;
    case TEXT:
        putchar('"');
        for (size_t i = 0; i < v->count; i++) {
            unsigned char c = (unsigned char)v->as.text[i];
            const char *means = "\"\\\b\f\n\r\t", *at = c ? strchr(means, c) : NULL;
            if (at) { putchar('\\'); putchar("\"\\bfnrt"[at - means]); }
            else if (c < 32) printf("\\u%04x", c);
            else putchar(c);
        }
        putchar('"');
        break;
    default:
        putchar(v->kind == ITEMS ? '[' : '{');
        for (size_t i = 0; i < v->count; i++) {
            if (i) putchar(v->kind == MEMBERS && i % 2 ? ':' : ',');
            write_value(&v->as.items[i]);
        }
        putchar(v->kind == ITEMS ? ']' : '}');
    }
}

/* Reads steps until 'end'. It trusts the question: this is the program that the other one is timed against. */
static size_t read_steps(const char *q, const char *end, Step **steps) {
    size_t count = 0, cap = 0;
    if (end - q == 1) return 0;
    while (q < end) {
        Step s = {.kind = MEMBER};
        if (*q == '.') {
            size_t n = strcspn(++q, ".[");
            if (q + n > end) n = end - q;
            s.name = (Value){.kind = TEXT, .as.text = must(strndup(q, n)), .count = n};
            q += n;
        } else if (q[1] == '*') { s.kind = EVERY; q += 3; }
        else if (q[1] == '?') {
            const char *close = end - 1, *space = memchr(q, ' ', end - q);
            while (*close != ']') close--;
            s.kind = WHERE;
            s.path_count = read_steps(q + 2, space ? space : close, &s.path);
            if (space) {
                s.op = space[2] == '=' && space[1] != '=' ? (space[1] == '<' ? 'l' : space[1] == '>' ? 'g' : '!') : space[1];
                file_at = strchr(space + 1, ' ');
                s.wanted = read_value();
            }
            q = close + 1;
        } else { char *after; s.kind = ITEM; s.place = strtol(q + 1, &after, 10); q = after + 1; }
        PUSH(*steps, count, cap, s);
    }
    return count;
}

static const Value *go(const Value *v, const Step *s) {
    if (v->kind == MEMBERS && s->kind == MEMBER) {
        for (size_t i = 0; i < v->count; i += 2) if (v->as.items[i].count == s->name.count && !memcmp(v->as.items[i].as.text, s->name.as.text, s->name.count)) return &v->as.items[i + 1];
    } else if (v->kind == ITEMS && s->kind == ITEM) {
        long place = s->place < 0 ? s->place + (long)v->count : s->place;
        if (place >= 0 && place < (long)v->count) return &v->as.items[place];
    }
    return NULL;
}

static int holds(const Value *v, const Step *s) {
    for (size_t i = 0; v && i < s->path_count; i++) v = go(v, &s->path[i]);
    if (!v || !s->op) return v != NULL;
    const Value *w = &s->wanted;
    int order;
    if (v->kind == TEXT && w->kind == TEXT) { order = memcmp(v->as.text, w->as.text, v->count < w->count ? v->count : w->count); if (!order) order = (v->count > w->count) - (v->count < w->count); }
    else if (v->kind == WHOLE && w->kind == WHOLE) order = (v->as.whole > w->as.whole) - (v->as.whole < w->as.whole);
    else if ((v->kind == WHOLE || v->kind == REAL) && (w->kind == WHOLE || w->kind == REAL)) {
        double a = v->kind == WHOLE ? (double)v->as.whole : v->as.real, b = w->kind == WHOLE ? (double)w->as.whole : w->as.real;
        order = (a > b) - (a < b);
    } else return s->op == '!' ? v->kind != w->kind : s->op == '=' && v->kind == w->kind;
    switch (s->op) { case '=': return !order; case '!': return order; case '<': return order < 0; case 'l': return order <= 0; case '>': return order > 0; default: return order >= 0; }
}

static void ask(const Value *v, const Step *steps, size_t count) {
    if (!count) { write_value(v); putchar('\n'); return; }
    if (steps->kind == EVERY && v->kind >= ITEMS) for (size_t i = v->kind == MEMBERS; i < v->count; i += v->kind == MEMBERS ? 2 : 1) ask(&v->as.items[i], steps + 1, count - 1);
    else if (steps->kind == WHERE && v->kind == ITEMS) { for (size_t i = 0; i < v->count; i++) if (holds(&v->as.items[i], steps)) ask(&v->as.items[i], steps + 1, count - 1); }
    else if ((v = go(v, steps))) ask(v, steps + 1, count - 1);
}

static void free_steps(Step *steps, size_t count) {
    for (size_t i = 0; i < count; i++) { free_steps(steps[i].path, steps[i].path_count); free_value(&steps[i].name); free_value(&steps[i].wanted); }
    free(steps);
}

int main(int argc, char **argv) {
    FILE *f = argc == 3 ? fopen(argv[1], "rb") : NULL;
    if (!f) { perror("ref"); return 1; }
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    rewind(f);
    char *text = must(malloc(size + 1));
    if (fread(text, 1, size, f) != (size_t)size) fail("cannot read");
    text[size] = 0;
    fclose(f);
    Step *steps = NULL;
    file_end = argv[2] + strlen(argv[2]);
    size_t count = read_steps(argv[2], file_end, &steps);
    file_at = text;
    file_end = text + size;
    Value v = read_value();
    skip_spaces();
    if (file_at < file_end) fail("something comes after the end");
    ask(&v, steps, count);
    free_value(&v);
    free_steps(steps, count);
    free(text);
}
