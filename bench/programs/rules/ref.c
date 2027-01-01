/* The same interpreter in C: a recursive parser, nodes in one array, and a walk over them for each record. */
#include "ref.h"
#include <setjmp.h>

typedef enum { NAME, NUMBER, TEXT, SYMBOL, END } Kind;
typedef struct { Kind kind; View text; long number; } Token;
typedef struct { Token *at; size_t used, cap; } Tokens;
typedef enum { MISSING, NUM, STR, TRUTH } Type;
typedef struct { Type type; long n; View text; } Value;
typedef enum { OR, AND, EQ, NE, LT, LE, GT, GE, ADD, SUB, MUL, DIV, REM, LITERAL, SLOT, NEG, NOT } Op;
typedef struct { Op op; int left, right; Value value; } Node;
typedef struct { int slot, value; } Set;
typedef struct { int condition; Set *sets; size_t used, cap; } Rule;

/* Texts made while a record is read and run live until the next record. */
typedef struct Block { struct Block *next; size_t used, cap; char at[]; } Block;
static Block *arena;

static char *take(size_t n) {
    if (!arena || arena->used + n > arena->cap) {
        size_t cap = n > 65536 ? n : 65536;
        Block *b = must(malloc(sizeof *b + cap));
        *b = (Block){arena, 0, cap};
        arena = b;
    }
    arena->used += n;
    return arena->at + arena->used - n;
}

static void release(void) {
    while (arena && arena->next) { Block *b = arena; arena = b->next; free(b); }
    if (arena) arena->used = 0;
}

static jmp_buf failed;
static const char *why;
static void fail(const char *text) { why = text; longjmp(failed, 1); }

static int name_byte(unsigned char b) { return b >= 128 || b == '_' || (b >= 'A' && b <= 'Z') || (b >= 'a' && b <= 'z') || (b >= '0' && b <= '9'); }

static void tokenize(const char *s, size_t n, Tokens *t) {
    static const char *symbols[] = {"==", "!=", "<=", ">=", "<", ">", "=", "+", "-", "*", "/", "%", "(", ")", ","};
    t->used = 0;
    for (size_t i = 0; i < n;) {
        char c = s[i];
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') { i++; continue; }
        if (c == '#') { while (i < n && s[i] != '\n') i++; continue; }
        Token token = {END, {s + i, 0}, 0};
        size_t start = i;
        if (c == '"') {
            size_t end = i + 1;
            while (end < n && s[end] != '"' && s[end] != '\n') end += s[end] == '\\' ? 2 : 1;
            if (end >= n || s[end] != '"') fail("a text has no closing quote");
            char *out = take(end - i), *p = out;
            for (i++; i < end; i++) {
                if (s[i] == '\\') { i++; if (s[i] != 'n' && s[i] != '"' && s[i] != '\\') fail("a bad backslash"); *p++ = s[i] == 'n' ? '\n' : s[i]; }
                else *p++ = s[i];
            }
            token.kind = TEXT;
            token.text = (View){out, p - out};
            i = end + 1;
        } else if (c >= '0' && c <= '9') {
            for (; i < n && name_byte(s[i]); i++) {
                if (s[i] < '0' || s[i] > '9' || i - start >= 18) fail("a bad number");
                token.number = token.number * 10 + s[i] - '0';
            }
            token.kind = NUMBER;
        } else if (name_byte(c)) {
            while (i < n && name_byte(s[i])) i++;
            token.kind = NAME;
            token.text.len = i - start;
        } else {
            for (int k = 0; k < 15 && !token.text.len; k++) {
                size_t len = strlen(symbols[k]);
                if (start + len <= n && !memcmp(s + start, symbols[k], len)) token.text.len = len;
            }
            if (!token.text.len) fail("a character with no meaning");
            token.kind = SYMBOL;
            i += token.text.len;
        }
        PUSH(t->at, t->used, t->cap, token);
    }
    PUSH(t->at, t->used, t->cap, ((Token){END, {"the end", 7}, 0}));
}

static Tokens source, line;
static size_t at;
static Node *nodes;
static size_t node_count, node_cap;
static Rule *rules;
static size_t rule_count, rule_cap;
static Map slots;
static const char **names;
static size_t name_count, name_cap;

static int is(Token t, const char *s) { return t.kind != TEXT && t.text.len == strlen(s) && !memcmp(t.text.at, s, t.text.len); }
static void expect(const char *s) { if (!is(source.at[at], s)) fail(s); at++; }
static int add(Node n) { PUSH(nodes, node_count, node_cap, n); return (int)node_count - 1; }

static int slot_of(View name) {
    Slot *s = map_put(&slots, name, (long)name_count);
    if (s->value == (long)name_count) PUSH(names, name_count, name_cap, s->name);
    return (int)s->value;
}

static int operator_of(Token t) {
    static const char *texts[] = {"or", "and", "==", "!=", "<", "<=", ">", ">=", "+", "-", "*", "/", "%"};
    if (t.kind == NAME || t.kind == SYMBOL) for (int i = 0; i < 13; i++) if (is(t, texts[i])) return i;
    return -1;
}

static int level_of(int op) { return op == OR ? 0 : op == AND ? 1 : op <= GE ? 2 : op <= SUB ? 3 : 4; }
static int expression(int level);

static int operand(void) {
    Token t = source.at[at++];
    if (t.kind == NUMBER) return add((Node){LITERAL, 0, 0, {NUM, t.number, {0}}});
    if (t.kind == TEXT) return add((Node){LITERAL, 0, 0, {STR, 0, t.text}});
    if (is(t, "true") || is(t, "false")) return add((Node){LITERAL, 0, 0, {TRUTH, is(t, "true"), {0}}});
    if (is(t, "not")) { int part = expression(2); return add((Node){NOT, part, 0, {0}}); }
    if (is(t, "-")) { int part = expression(5); return add((Node){NEG, part, 0, {0}}); }
    if (is(t, "(")) { int part = expression(0); expect(")"); return part; }
    if (t.kind != NAME) fail("expected a value");
    return add((Node){SLOT, slot_of(t.text), 0, {0}});
}

static int expression(int level) {
    int left = operand();
    for (;;) {
        int op = operator_of(source.at[at]);
        if (op < 0 || level_of(op) < level) return left;
        at++;
        int right = expression(level_of(op) + 1);
        left = add((Node){(Op)op, left, right, {0}});
    }
}

static void parse(void) {
    while (source.at[at].kind != END) {
        Rule r = {0};
        expect("rule"); at++; expect("when");
        r.condition = expression(0);
        expect("then");
        do {
            Set s = {slot_of(source.at[at++].text), 0};
            expect("=");
            s.value = expression(0);
            PUSH(r.sets, r.used, r.cap, s);
        } while (source.at[at].kind != END && !is(source.at[at], "rule"));
        PUSH(rules, rule_count, rule_cap, r);
    }
}

static int order(View a, View b) {
    int c = memcmp(a.at, b.at, a.len < b.len ? a.len : b.len);
    return c ? c : a.len < b.len ? -1 : a.len > b.len;
}

static Value number(long n) { return (Value){NUM, n, {0}}; }
static Value truth(int b) { return (Value){TRUTH, b, {0}}; }

static Value evaluate(int i, const Value *values) {
    const Node *n = &nodes[i];
    if (n->op == LITERAL) return n->value;
    if (n->op == SLOT) { if (values[n->left].type == MISSING) fail("no value"); return values[n->left]; }
    Value a = evaluate(n->left, values), b;
    if (n->op == NEG) { if (a.type != NUM) fail("'-' wants a number"); return number(-a.n); }
    if (n->op == NOT) { if (a.type != TRUTH) fail("'not' wants true or false"); return truth(!a.n); }
    if (a.type == TRUTH && ((n->op == AND && !a.n) || (n->op == OR && a.n))) return a;
    b = evaluate(n->right, values);
    if (a.type != b.type) fail("two different kinds");
    if (n->op >= EQ && n->op <= GE && (a.type != TRUTH || n->op <= NE)) {
        int c = a.type == STR ? order(a.text, b.text) : (a.n > b.n) - (a.n < b.n);
        switch (n->op) {
            case EQ: return truth(c == 0);
            case NE: return truth(c != 0);
            case LT: return truth(c < 0);
            case LE: return truth(c <= 0);
            case GT: return truth(c > 0);
            default: return truth(c >= 0);
        }
    }
    if (a.type == TRUTH && n->op <= AND) return b;
    if (a.type == STR && n->op == ADD) {
        char *t = take(a.text.len + b.text.len);
        memcpy(t, a.text.at, a.text.len);
        memcpy(t + a.text.len, b.text.at, b.text.len);
        return (Value){STR, 0, {t, a.text.len + b.text.len}};
    }
    long r = 0;
    if (a.type != NUM) fail("the wrong kind");
    switch (n->op) {
        case ADD: if (__builtin_add_overflow(a.n, b.n, &r)) fail("too large"); return number(r);
        case SUB: if (__builtin_sub_overflow(a.n, b.n, &r)) fail("too large"); return number(r);
        case MUL: if (__builtin_mul_overflow(a.n, b.n, &r)) fail("too large"); return number(r);
        case DIV: if (!b.n) fail("a division by zero"); return number(a.n / b.n);
        case REM: if (!b.n) fail("a division by zero"); return number(a.n % b.n);
        default: fail("the wrong kind"); return a;
    }
}

static void read_record(Value *values) {
    Token *t = line.at;
    while (t->kind != END) {
        if (t != line.at) { if (!is(*t, ",")) fail("expected ','"); t++; }
        if (t->kind != NAME || !is(t[1], "=")) fail("expected 'name = value'");
        int minus = is(t[2], "-");
        Token v = t[2 + minus];
        Value value = {MISSING, 0, {0}};
        if (v.kind == NUMBER) value = number(minus ? -v.number : v.number);
        else if (v.kind == TEXT && !minus) value = (Value){STR, 0, v.text};
        else if (!minus && (is(v, "true") || is(v, "false"))) value = truth(is(v, "true"));
        else fail("expected a value");
        Slot *s = map_find(&slots, t->text);
        if (s) values[s->value] = value;
        t += 3 + minus;
    }
}

static void show(Value v) {
    if (v.type == NUM) { printf("%ld", v.n); return; }
    if (v.type == TRUTH) { fputs(v.n ? "true" : "false", stdout); return; }
    putchar('"');
    for (size_t i = 0; i < v.text.len; i++) {
        char c = v.text.at[i];
        if (c == '\n') fputs("\\n", stdout);
        else { if (c == '"' || c == '\\') putchar('\\'); putchar(c); }
    }
    putchar('"');
}

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    FILE *f = fopen(argv[2], "r"), *data = fopen(argv[3], "r");
    if (!f || !data) { perror("ref"); return 1; }
    char *text = NULL, *buf = NULL;
    size_t cap = 0, buf_cap = 0;
    ssize_t n = getdelim(&text, &cap, 0, f);
    fclose(f);
    if (setjmp(failed)) { fprintf(stderr, "rules: %s\n", why); return 1; }
    if (n > 0) { tokenize(text, n, &source); parse(); }
    Block *kept = arena;            /* texts of the rules stay */
    arena = NULL;
    Value *values = must(malloc((name_count + 1) * sizeof *values));
    char *changed = must(malloc(name_count + 1));
    volatile int bad = 0;
    for (volatile long number = 1; (n = getline(&buf, &buf_cap, data)) > 0; number++) {
        release();
        if (setjmp(failed)) { fprintf(stderr, "record %ld: %s\n", number, why); bad = 1; continue; }
        for (size_t i = 0; i < name_count; i++) values[i].type = MISSING;
        memset(changed, 0, name_count);
        tokenize(buf, n, &line);
        read_record(values);
        for (size_t r = 0; r < rule_count; r++) {
            Value holds = evaluate(rules[r].condition, values);
            if (holds.type != TRUTH) fail("'when' wants true or false");
            if (!holds.n) continue;
            for (size_t s = 0; s < rules[r].used; s++) {
                values[rules[r].sets[s].slot] = evaluate(rules[r].sets[s].value, values);
                changed[rules[r].sets[s].slot] = 1;
            }
        }
        printf("%ld: ", (long)number);
        int any = 0;
        for (size_t i = 0; i < name_count; i++)
            if (changed[i]) { if (any) fputs(", ", stdout); any = 1; printf("%s = ", names[i]); show(values[i]); }
        puts(any ? "" : "nothing");
    }
    release(); free(arena);
    while (kept) { Block *b = kept; kept = b->next; free(b); }
    for (size_t r = 0; r < rule_count; r++) free(rules[r].sets);
    free(rules); free(nodes); free(names); free(values); free(changed); free(text); free(buf); free(source.at); free(line.at); map_free(&slots); fclose(data);
    return bad;
}
