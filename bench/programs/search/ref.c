/* The same index and ranking in C. */
#include "ref.h"
#include <dirent.h>
#include <math.h>
#include <sys/stat.h>

typedef struct { int document, count; } Posting;
typedef struct { Posting *at; int used, cap; } Postings;
typedef struct { char *name; long length; } Document;
typedef struct { long points; const char *name; } Hit;

static Document *documents;
static size_t document_count, document_cap;
static Map words;                       /* word -> its number, in the order they were first seen */
static Postings *postings;
static const char **names;
static size_t posting_cap, name_cap, name_count;

static Postings *postings_of(View word) {
    Slot *s = map_put(&words, word, (long)name_count);
    if (s->value == (long)name_count) {
        size_t n = name_count;
        PUSH(postings, n, posting_cap, ((Postings){0}));
        PUSH(names, name_count, name_cap, s->name);
    }
    return &postings[s->value];
}

/* Calls 'use' for every word; the text is changed in place. */
static long each_word(char *t, size_t n, void (*use)(View)) {
    static const char *marks[] = {"\u060C", "\u061B", "\u061F"};
    long found = 0;
    size_t start = 0;
    int inside = 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = t[i];
        if (c >= 'A' && c <= 'Z') c = t[i] = (char)(c + 32);
        if (c == 0xD8 && i + 1 < n)
            for (int k = 0; k < 3; k++) if (!memcmp(t + i, marks[k], 2)) { t[i] = t[i + 1] = ' '; c = ' '; }
        int letter = c >= 128 || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
        if (letter && !inside) { start = i; inside = 1; }
        if (!letter && inside) { use((View){t + start, i - start}); found++; inside = 0; }
    }
    if (inside) { use((View){t + start, n - start}); found++; }
    return found;
}

static void count_word(View w) {
    Postings *p = postings_of(w);
    if (p->used && p->at[p->used - 1].document == (int)document_count) p->at[p->used - 1].count++;
    else PUSH(p->at, p->used, p->cap, ((Posting){(int)document_count, 1}));
}

static char *read_all(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); exit(1); }
    fseek(f, 0, SEEK_END);
    *n = ftell(f);
    rewind(f);
    char *t = must(malloc(*n + 1));
    if (fread(t, 1, *n, f) != *n) exit(1);
    t[*n] = 0;
    fclose(f);
    return t;
}

static void add_folder(const char *folder, const char *prefix) {
    struct dirent **list;
    int n = scandir(folder, &list, NULL, alphasort);
    if (n < 0) { perror(folder); exit(1); }
    for (int i = 0; i < n; i++) {
        const char *d = list[i]->d_name;
        if (strcmp(d, ".") && strcmp(d, "..")) {
            char full[4096], name[4096];
            struct stat st;
            snprintf(full, sizeof full, "%s/%s", folder, d);
            snprintf(name, sizeof name, "%s%s", prefix, d);
            if (stat(full, &st)) { perror(full); exit(1); }
            if (S_ISDIR(st.st_mode)) { strcat(name, "/"); add_folder(full, name); }
            else {
                size_t len;
                char *text = read_all(full, &len);
                long length = each_word(text, len, count_word);
                PUSH(documents, document_count, document_cap, ((Document){must(strdup(name)), length}));
                free(text);
            }
        }
        free(list[i]);
    }
    free(list);
}

typedef struct { char *at; size_t len, cap; } Buffer;

static void put(Buffer *b, const char *s, size_t n) {
    if (b->len + n > b->cap) b->at = must(realloc(b->at, b->cap = (b->len + n) * 2));
    memcpy(b->at + b->len, s, n);
    b->len += n;
}

static void put_number(Buffer *b, char before, long n) {
    char digits[24], *p = digits + sizeof digits;
    do *--p = (char)('0' + n % 10); while (n /= 10);
    *--p = before;
    put(b, p, digits + sizeof digits - p);
}

static uint32_t sum;

static void end_line(FILE *f, Buffer *b) {
    sum = crc32_update(sum, b->at, b->len);
    put(b, "\n", 1);
    fwrite(b->at, 1, b->len, f);
    b->len = 0;
}

static void save(const char *path) {
    FILE *f = fopen(path, "w");
    if (!f) { perror(path); exit(1); }
    Buffer b = {0};
    put(&b, "search-index 1", 14); end_line(f, &b);
    put(&b, "documents", 9); put_number(&b, ' ', (long)document_count); end_line(f, &b);
    for (size_t i = 0; i < document_count; i++) {
        char length[24];
        put(&b, length, snprintf(length, sizeof length, "%ld ", documents[i].length));
        put(&b, documents[i].name, strlen(documents[i].name));
        end_line(f, &b);
    }
    put(&b, "words", 5); put_number(&b, ' ', (long)name_count); end_line(f, &b);
    for (size_t w = 0; w < name_count; w++) {
        put(&b, names[w], strlen(names[w]));
        for (int i = 0; i < postings[w].used; i++) { put_number(&b, ' ', postings[w].at[i].document); put_number(&b, ':', postings[w].at[i].count); }
        end_line(f, &b);
    }
    fprintf(f, "end %u\n", sum);
    free(b.at);
    if (fclose(f)) exit(1);
}

static void damaged(void) { fputs("damaged index\n", stderr); exit(1); }

static void load(const char *path) {
    size_t n;
    char *text = read_all(path, &n), *p = text, *end;
    if (strncmp(p, "search-index 1\ndocuments ", 25)) damaged();
    long count = strtol(p + 25, &p, 10);
    for (long i = 0; i < count; i++) {
        long length = strtol(p + 1, &p, 10);
        if (*p++ != ' ' || !(end = strchr(p, '\n'))) damaged();
        *end = 0;
        PUSH(documents, document_count, document_cap, ((Document){must(strdup(p)), length}));
        p = end;
        *p = '\n';
    }
    if (strncmp(p, "\nwords ", 7)) damaged();
    count = strtol(p + 7, &p, 10);
    for (long i = 0; i < count; i++) {
        char *word = ++p;
        while (*p && *p != ' ') p++;
        Postings *list = postings_of((View){word, p - word});
        while (*p == ' ') {
            long d = strtol(p + 1, &p, 10);
            if (*p != ':' || d < 0 || d >= (long)document_count) damaged();
            long c = strtol(p + 1, &p, 10);
            PUSH(list->at, list->used, list->cap, ((Posting){(int)d, (int)c}));
        }
        if (*p != '\n') damaged();
    }
    uint32_t total = 0;                 /* of the lines, without their endings */
    for (char *line = text; line <= p; line = end + 1) { end = strchr(line, '\n'); total = crc32_update(total, line, end - line); }
    if (strncmp(p, "\nend ", 5) || strtoul(p + 5, NULL, 10) != total) damaged();
    free(text);
}

static double *scores, average;

static void score_word(View w) {
    Slot *s = map_find(&words, w);
    if (!s) return;
    Postings *p = &postings[s->value];
    double weight = log(1.0 + ((double)(document_count - p->used) + 0.5) / (p->used + 0.5));
    for (int i = 0; i < p->used; i++) {
        double length = documents[p->at[i].document].length / average, c = p->at[i].count;
        scores[p->at[i].document] += weight * c * (1.2 + 1.0) / (c + 1.2 * (1.0 - 0.75 + 0.75 * length));
    }
}

static int better(const void *a, const void *b) {
    const Hit *x = a, *y = b;
    if (x->points != y->points) return x->points > y->points ? -1 : 1;
    return strcmp(x->name, y->name);
}

static void answer(char *query, size_t n) {
    static Hit *hits;
    if (!hits) hits = must(malloc((document_count + 1) * sizeof(Hit)));

    char *shown = must(strndup(query, n));
    memset(scores, 0, document_count * sizeof *scores);
    each_word(query, n, score_word);
    size_t used = 0;
    for (size_t i = 0; i < document_count; i++) if (scores[i] > 0) hits[used++] = (Hit){lround(scores[i] * 1000000.0), documents[i].name};
    qsort(hits, used, sizeof(Hit), better);
    printf("%zu documents for: %s\n", used, shown);
    for (size_t i = 0; i < used && i < 10; i++) printf("  %.4f  %s\n", hits[i].points / 1000000.0, hits[i].name);
    free(shown);
}

int main(int argc, char **argv) {
    if (argc == 4 && !strcmp(argv[1], "index")) {
        add_folder(argv[2], "");
        save(argv[3]);
        printf("documents: %zu\nwords: %zu\n", document_count, name_count);
        return 0;
    }
    if (argc != 3) return 2;
    load(argv[2]);
    long total = 0;
    for (size_t i = 0; i < document_count; i++) total += documents[i].length;
    average = total ? (double)total / document_count : 1.0;
    scores = must(calloc(document_count + 1, sizeof *scores));
    char *line = NULL;
    size_t cap = 0;
    ssize_t n;
    while ((n = getline(&line, &cap, stdin)) > 0) answer(line, line[n - 1] == '\n' ? n - 1 : n);
}
