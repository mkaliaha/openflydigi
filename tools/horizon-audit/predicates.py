#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Record the x86 flag producer for each stock racing condition in the pinned executable."""

import argparse
import csv
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

from inventory import CONDITIONS, ControlFlow, catalog


ENGINE_SHA256 = "f98397ae3fdef32925335c64b5d6b446b9e67c498502f8b3233a4a77498ffb26"
# The ordered keys match the Intel condition codes used by the runtime ledger.
PREDICATES = {
    "o": ("OF", "OF"), "no": ("!OF", "OF"),
    "b": ("CF", "CF"), "ae": ("!CF", "CF"),
    "e": ("ZF", "ZF"), "ne": ("!ZF", "ZF"),
    "be": ("CF || ZF", "CF ZF"), "a": ("!CF && !ZF", "CF ZF"),
    "s": ("SF", "SF"), "ns": ("!SF", "SF"),
    "p": ("PF", "PF"), "np": ("!PF", "PF"),
    "l": ("SF != OF", "SF OF"), "ge": ("SF == OF", "SF OF"),
    "le": ("ZF || SF != OF", "ZF SF OF"), "g": ("!ZF && SF == OF", "ZF SF OF"),
}
# Explicitly known preservers. In particular SIMD integer arithmetic and
# floating arithmetic here do not modify RFLAGS. Unknown opcodes are barriers.
PRESERVE = set("""
    addsd addss andps cdqe cqo cvtdq2pd cvtdq2ps cvtpd2ps cvtps2pd cvtsd2ss
    cvtsi2sd cvtsi2ss cvtss2sd cvttsd2si cvttss2si divsd divss lea maxsd
    maxss minsd minss mov movabs movaps movd movdqa movdqu movq movsd movss
    movsx movsxd movups movzx mulsd mulss nop pabsd paddb pmaxsd pmovzxbd
    pop psrldq psubd push subsd subss xchg xorps jmp
""".split())
PRESERVE.update(prefix + cc for prefix in ("j", "cmov", "set") for cc in CONDITIONS)
ARITHMETIC = {"add", "adc", "sub", "sbb", "cmp", "neg", "and", "or", "xor", "test",
              "comisd", "comiss", "ucomisd", "ucomiss"}
SHIFTS = {"shl", "shr", "sar", "rcl"}


def operand_width(operand):
    for size, bits in (("BYTE", 8), ("WORD", 16), ("DWORD", 32), ("QWORD", 64)):
        if operand.startswith(size + " PTR "):
            return bits
    registers = ((r"[abcd][lh]|[sb]pl|[sd]il|r(?:[89]|1[0-5])b", 8),
                 (r"[abcd]x|[sb]p|[sd]i|r(?:[89]|1[0-5])w", 16),
                 (r"e(?:[abcd]x|[sb]p|[sd]i)|r(?:[89]|1[0-5])d", 32),
                 (r"r(?:[abcd]x|[sb]p|[sd]i|[89]|1[0-5])", 64))
    return next((bits for pattern, bits in registers if re.fullmatch(pattern, operand)), None)


def flag_action(op, operands, flag):
    """Return write, preserve, or the reason this instruction is a barrier."""
    if op in PRESERVE:
        return "preserve"
    if op in ARITHMETIC:
        return "write"
    if op in ("inc", "dec"):
        return "preserve" if flag == "CF" else "write"
    if op in ("bt", "btr", "bts"):
        return {"CF": "write", "ZF": "preserve"}.get(flag, "undefined")
    if op in ("imul", "mul"):
        return "write" if flag in ("CF", "OF") else "undefined"
    if op in ("div", "idiv"):
        return "undefined"
    if op == "call":
        return "call-clobber"
    if op in SHIFTS:
        if op == "rcl" and flag not in ("CF", "OF"):
            return "preserve"
        parts = [s.strip() for s in operands.split("#", 1)[0].split(",")]
        width = operand_width(parts[0])
        if width is None or len(parts) != 2 or not re.fullmatch(r"0x[0-9a-f]+|[0-9]+", parts[1]):
            return "unknown-shift-count-or-width"
        count = int(parts[1], 0) & (63 if width == 64 else 31)
        if count == 0:
            return "preserve"
        if flag == "OF" and count != 1:
            return "undefined"
        if op == "rcl" and count % (width + 1) == 0:
            return "preserve"
        if op in ("shl", "shr") and flag == "CF" and count >= width:
            return "undefined"
        return "write"
    return "unknown-instruction"


@dataclass(frozen=True)
class Source:
    status: str
    address: int


def find_sources(flow, site, flag):
    """Trace each incoming path up to a flag writer or an explicit boundary."""
    if site.owner in flow.indirect_jumps:
        return {Source("indirect-targets-unresolved", site.address)}
    found = set()
    pending = [(site.address, frozenset())]
    while pending:
        pc, path = pending.pop()
        if pc in path:
            found.add(Source("cycle", pc))
            continue
        if pc in flow.entries:
            found.add(Source("routine-entry", pc))
            continue
        predecessors = flow.predecessors.get(pc)
        if not predecessors:
            found.add(Source("no-predecessor", pc))
            continue
        for previous in predecessors:
            owner, op, operands = flow.instructions[previous]
            if owner != site.owner:
                found.add(Source("routine-boundary", previous))
                continue
            action = flag_action(op, operands, flag)
            if action == "preserve":
                pending.append((previous, path | {pc}))
            else:
                found.add(Source(action, previous))
    return found


def instruction(flow, pc):
    _, op, operands = flow.instructions[pc]
    return (op + " " + operands).strip()


def write_ledger(executable, output):
    if hashlib.sha256(executable.read_bytes()).hexdigest() != ENGINE_SHA256:
        raise ValueError("the predicate ledger requires the pinned xHaptics Engine.exe 5.0.2.12")
    if set(PREDICATES) != set(CONDITIONS):
        raise ValueError("inventory and predicate condition codes differ")
    flow = ControlFlow()
    _, sites, _, _ = catalog(executable, flow=flow)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(("routine_rva", "site_rva", "instruction", "condition", "condition_flags",
                         "status", "producer_rva", "producer_instruction", "per_flag_evidence"))
        for site in sites:
            expression, flags = PREDICATES[site.condition]
            sources = {flag: find_sources(flow, site, flag) for flag in flags.split()}
            unique = set.union(*sources.values())
            evidence = " | ".join(
                f"{flag}={s.status}@{s.address:x} {instruction(flow, s.address)}"
                for flag, values in sources.items() for s in sorted(values, key=lambda value: value.address)
            )
            producer = None
            if len(unique) == 1:
                result, = unique
                status = result.status
                if status == "write":
                    status = "resolved"
                    producer = result.address
            elif any(len(values) > 1 for values in sources.values()):
                status = "merge-producers" if all(s.status == "write" for s in unique) else "merge-unresolved"
            else:
                status = "split-producers" if all(s.status == "write" for s in unique) else "mixed-or-unresolved"
            writer.writerow((f"{site.owner:x}", f"{site.address:x}", instruction(flow, site.address),
                             expression, flags, status, f"{producer:x}" if producer is not None else "",
                             instruction(flow, producer) if producer is not None else "", evidence))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    parser.add_argument("output_csv", type=Path)
    args = parser.parse_args()
    write_ledger(args.engine, args.output_csv)
