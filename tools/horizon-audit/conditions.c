// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Count selected x86 conditions inside the local Unicorn replay. Go through the
// caller's Unicorn handle so that both sides use the same library instance.
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

typedef int (*read_register)(void *, int, void *);

enum { JUMP = 1, FLAGS = 2 };
struct site {
    uint32_t target;
    unsigned char kind;
    unsigned char condition;
    unsigned char seen;
};

static struct site *sites;
static uint64_t first;
static size_t span;
static struct site *pending_jump;
static read_register read_reg;
static int flags_register;
static int read_failed;

int initialize(uint64_t start, size_t size, read_register reader, int flags_id) {
    free(sites);
    sites = calloc(size, sizeof(*sites));
    first = start;
    span = size;
    read_reg = reader;
    flags_register = flags_id;
    pending_jump = NULL;
    read_failed = 0;
    return sites != NULL;
}

void watch(uint32_t offset, unsigned char kind, unsigned char condition, uint32_t target) {
    sites[offset] = (struct site){.target=target, .kind=kind, .condition=condition};
}

static int holds(unsigned char condition, uint32_t flags) {
    int carry = flags & 1, parity = (flags >> 2) & 1, zero = (flags >> 6) & 1;
    int sign = (flags >> 7) & 1, overflow = (flags >> 11) & 1;
    switch (condition) {
        case 0: return overflow;
        case 1: return !overflow;
        case 2: return carry;
        case 3: return !carry;
        case 4: return zero;
        case 5: return !zero;
        case 6: return carry || zero;
        case 7: return !carry && !zero;
        case 8: return sign;
        case 9: return !sign;
        case 10: return parity;
        case 11: return !parity;
        case 12: return sign != overflow;
        case 13: return sign == overflow;
        case 14: return zero || sign != overflow;
        case 15: return !zero && sign == overflow;
    }
    abort();
}

// Called immediately before the instruction. A jump is classified by its
// actual successor; CMOVcc and SETcc use the pre-instruction condition flags.
void instruction(void *vm, uint64_t address, uint32_t length, void *unused) {
    (void)length;
    (void)unused;
    size_t i = address - first;
    if (pending_jump) {
        pending_jump->seen |= i == pending_jump->target ? 2 : 1;
        pending_jump = NULL;
    }
    if (i >= span) return;
    struct site *s = &sites[i];
    if (s->seen == 3 || !s->kind) return;
    if (s->kind == JUMP) {
        pending_jump = s;
    } else {
        uint32_t flags;
        if (read_reg(vm, flags_register, &flags)) {
            read_failed = 1;
            return;
        }
        s->seen |= holds(s->condition, flags) ? 2 : 1;
    }
}

int outcome(uint32_t offset) { return read_failed ? -1 : sites[offset].seen; }
