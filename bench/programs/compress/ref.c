/* The same form in C: a heap for the lengths, canonical codes, blocks of 64 KB, and a table of 11 bits to read codes. */
#include "ref.h"

enum { BLOCK = 65536, QUICK = 11, LONGEST = 48, HEAD = 272 };
typedef struct { long weight; int number; } Group;

static int before(const Group *a, const Group *b) { return a->weight != b->weight ? a->weight < b->weight : a->number < b->number; }

static void push(Group *heap, int *used, Group g) {
    int i = (*used)++;
    for (; i > 0 && before(&g, &heap[(i - 1) / 2]); i = (i - 1) / 2) heap[i] = heap[(i - 1) / 2];
    heap[i] = g;
}

static Group pop(Group *heap, int *used) {
    Group top = heap[0], last = heap[--*used];
    int i = 0;
    for (int child; (child = 2 * i + 1) < *used; i = child) {
        if (child + 1 < *used && before(&heap[child + 1], &heap[child])) child++;
        if (!before(&heap[child], &last)) break;
        heap[i] = heap[child];
    }
    heap[i] = last;
    return top;
}

static void lengths_for(const long *counts, unsigned char *lengths) {
    Group heap[256];
    int used = 0, last = 255, above[512] = {0}, depth[512] = {0};
    for (int i = 0; i < 256; i++) if (counts[i]) push(heap, &used, (Group){counts[i], i});
    if (used == 1) lengths[heap[0].number] = 1;
    if (used < 2) return;
    while (used > 1) {
        Group a = pop(heap, &used), b = pop(heap, &used);
        above[a.number] = above[b.number] = ++last;
        push(heap, &used, (Group){a.weight + b.weight, last});
    }
    for (int i = last - 1; i >= 0; i--) if (above[i]) depth[i] = depth[above[i]] + 1;
    for (int i = 0; i < 256; i++) lengths[i] = (unsigned char)depth[i];
}

static int fail(const char *why) { fprintf(stderr, "ref: %s\n", why); return 1; }

static int pack(FILE *in, FILE *out) {
    static unsigned char block[BLOCK], packed[BLOCK * 8];
    long counts[256] = {0};
    uint64_t codes[256], size = 0, code = 0;
    uint32_t sum = 0;
    unsigned char head[HEAD] = "HUF1", *lengths = head + 16;
    size_t n;
    while ((n = fread(block, 1, BLOCK, in))) {
        size += n;
        sum = crc32_update(sum, (char *)block, n);
        for (size_t i = 0; i < n; i++) counts[block[i]]++;
    }
    lengths_for(counts, lengths);
    for (int i = 0; i < 8; i++) head[4 + i] = (unsigned char)(size >> (56 - 8 * i));
    for (int i = 0; i < 4; i++) head[12 + i] = (unsigned char)(sum >> (24 - 8 * i));
    for (int length = 1; length <= LONGEST; length++) {
        code <<= 1;
        for (int i = 0; i < 256; i++) if (lengths[i] == length) codes[i] = code++;
    }
    fwrite(head, 1, HEAD, out);
    rewind(in);
    uint64_t bits = 0;
    int waiting = 0;
    while ((n = fread(block, 1, BLOCK, in))) {
        size_t used = 0;
        for (size_t i = 0; i < n; i++) {
            bits = bits << lengths[block[i]] | codes[block[i]];
            waiting += lengths[block[i]];
            while (waiting >= 8) packed[used++] = (unsigned char)(bits >> (waiting -= 8));
        }
        fwrite(packed, 1, used, out);
    }
    if (waiting) putc((int)(bits << (8 - waiting)) & 0xFF, out);
    return 0;
}

static int unpack(FILE *in, FILE *out) {
    static unsigned char block[BLOCK], plain[BLOCK];
    unsigned char head[HEAD], bytes[256];
    int quick[1 << QUICK] = {0}, place[LONGEST + 1], count[LONGEST + 1] = {0}, filled = 0;
    uint64_t first[LONGEST + 1], code = 0, size = 0, bits = 0;
    uint32_t sum = 0, wanted = 0;
    if (fread(head, 1, HEAD, in) != HEAD || memcmp(head, "HUF1", 4)) return fail("not packed");
    for (int i = 0; i < 8; i++) size = size << 8 | head[4 + i];
    for (int i = 0; i < 4; i++) wanted = wanted << 8 | head[12 + i];
    for (int length = 1; length <= LONGEST; length++) {
        first[length] = code <<= 1;
        place[length] = filled;
        for (int i = 0; i < 256; i++) if (head[16 + i] == length) {
            bytes[filled++] = (unsigned char)i;
            if (code >> length) return fail("bad codes");
            if (length <= QUICK) for (int low = 0; low < 1 << (QUICK - length); low++) quick[(code << (QUICK - length)) + low] = i * 64 + length;
            code++;
            count[length]++;
        }
    }
    size_t have = 0, at = 0;
    int waiting = 0;
    while (size) {
        size_t n = size < BLOCK ? size : BLOCK;
        for (size_t i = 0; i < n; i++) {
            while (waiting < LONGEST) {
                if (at == have) { at = 0; if (!(have = fread(block, 1, BLOCK, in))) break; }
                bits = bits << 8 | block[at++];
                waiting += 8;
            }
            int found = quick[waiting >= QUICK ? bits >> (waiting - QUICK) : bits << (QUICK - waiting)], length = found & 63;
            plain[i] = (unsigned char)(found >> 6);
            if (!found)
                for (length = QUICK + 1; ; length++) {
                    if (length > LONGEST || length > waiting) return fail("damaged");
                    uint64_t after = (bits >> (waiting - length)) - first[length];
                    if (after < (uint64_t)count[length]) { plain[i] = bytes[place[length] + after]; break; }
                }
            if (length > waiting) return fail("damaged");
            waiting -= length;
            bits &= ((uint64_t)1 << waiting) - 1;
        }
        sum = crc32_update(sum, (char *)plain, n);
        fwrite(plain, 1, n, out);
        size -= n;
    }
    return sum == wanted ? 0 : fail("bad checksum");
}

int main(int argc, char **argv) {
    if (argc != 4) return fail("usage");
    FILE *in = fopen(argv[2], "rb"), *out = in ? fopen(argv[3], "wbx") : NULL;
    if (!out) { perror("ref"); return 1; }
    int code = strcmp(argv[1], "pack") ? unpack(in, out) : pack(in, out);
    fclose(in);
    if (fclose(out)) { perror("ref"); return 1; }
    return code;
}
