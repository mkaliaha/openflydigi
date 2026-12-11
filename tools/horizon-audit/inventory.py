# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Find the direct runtime call graph and x86 conditions in the pinned racing adapter."""

import bisect
from collections import defaultdict
from dataclasses import dataclass, field
import re
import subprocess

import pefile

# The racing code occupies this part of .text in the pinned executable. Each
# call crossing the boundary is included in the separate dependency report.
START = 0x1f0000
END = 0x218000
ROOTS = (0x1f3330, 0x1fc560, 0x1fa2b0)
CONDITIONS = "o no b ae e ne be a s ns p np l ge le g".split()


@dataclass(frozen=True)
class Site:
    owner: int
    address: int
    operation: str
    condition: str
    target: int | None


@dataclass
class ControlFlow:
    instructions: dict = field(default_factory=dict)
    predecessors: dict = field(default_factory=lambda: defaultdict(set))
    entries: set = field(default_factory=set)
    indirect_jumps: set = field(default_factory=set)


def catalog(executable, *, flow=None):
    pe = pefile.PE(str(executable))
    base = pe.OPTIONAL_HEADER.ImageBase
    listing = subprocess.check_output(
        ["objdump", "-d", "-Mintel", "--no-show-raw-insn", "-w",
         f"--start-address={base + START}", f"--stop-address={base + END}", str(executable)],
        text=True,
    )
    ops = {}
    for line in listing.splitlines():
        match = re.match(r"^\s*([0-9a-f]+):\s+(\S+)\s*(.*)", line)
        if match:
            addr, opcode, arg = match.groups()
            ops[int(addr, 16) - base] = (opcode, arg)
    addresses = sorted(ops)
    following = dict(zip(addresses, addresses[1:]))
    # Chained unwind records frequently split a single routine into many
    # contiguous fragments. Treat all fragments as belonging to their root.
    fragments = {e.struct.BeginAddress: e for e in pe.DIRECTORY_ENTRY_EXCEPTION}
    owners = {}
    for begin, entry in fragments.items():
        if begin not in ops:
            continue
        root = begin
        while fragments[root].unwindinfo.Flags & 4:
            root = fragments[root].unwindinfo.FunctionEntry
        lo = bisect.bisect_left(addresses, begin)
        hi = bisect.bisect_left(addresses, entry.struct.EndAddress)
        for pc in addresses[lo:hi]:
            owners[pc] = root

    def destination(arg):
        if not arg.startswith("0x"):
            return None
        return int(arg.split()[0], 16) - base

    # Leaf routines often have no unwind record. Direct call targets provide
    # their entries; walk actual successors to their returns and tail calls.
    entries = {destination(arg) for op, arg in ops.values() if op == "call"}
    entries.update(owners.values())
    if flow is not None:
        flow.entries.update(address for address in entries if address is not None)
        flow.entries.update(ROOTS)
    sites = {}
    calls = set()
    functions = set()
    pending_functions = list(ROOTS)
    decoded = {}
    while pending_functions:
        function = pending_functions.pop()
        if function in functions:
            continue
        functions.add(function)
        pending = [function]
        while pending:
            pc = pending.pop()
            if pc in decoded:
                continue
            decoded[pc] = function
            op, arg = ops[pc]
            if flow is not None:
                flow.instructions[pc] = (function, op, arg)
            if op in ("ret", "retq", "int3", "ud2"):
                continue
            if op in ("call", "jmp") or op.startswith("j"):
                target = destination(arg)
                if target is None:
                    calls.add((function, pc, op, arg))
                    if flow is not None and op == "jmp":
                        flow.indirect_jumps.add(function)
                elif not START <= target < END:
                    calls.add((function, pc, op, hex(target)))
                else:
                    if target not in ops:
                        raise ValueError(f"unresolved instruction boundary {target:x} reached at {pc:x}")
                    next_owner = owners.get(target, target if target in entries else function)
                    if op == "call" or next_owner != function:
                        calls.add((function, pc, op, hex(next_owner)))
                        pending_functions.append(next_owner)
                        if flow is not None:
                            flow.entries.add(target)
                    else:
                        pending.append(target)
                        if flow is not None:
                            flow.predecessors[target].add(pc)
                if op == "jmp":
                    continue
            for prefix in ("cmov", "set", "j"):
                if op.startswith(prefix) and op[len(prefix):] in CONDITIONS:
                    target = destination(arg) if prefix == "j" else None
                    if prefix == "j" and target is None:
                        raise ValueError(f"unknown conditional jump at {pc:x}")
                    sites[pc] = Site(function, pc, op, op[len(prefix):], target)
                    break
            else:
                if op.startswith(("j", "cmov", "set", "loop")):
                    raise ValueError(f"unhandled condition {op} at {pc:x}")
            pending.append(following[pc])
            if flow is not None:
                flow.predecessors[following[pc]].add(pc)

    dependencies = defaultdict(set)
    for caller, site, op, dest in sorted(calls):
        dependencies[caller].add((site, op, dest))
    return base, sorted(sites.values(), key=lambda s: s.address), sorted(functions), dependencies
