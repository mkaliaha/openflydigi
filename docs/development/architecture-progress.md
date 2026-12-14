# Architecture migration progress

This is the implementation record for the [plan](architecture-plan.md).
The [review](architecture-review.md) describes the starting point at
`4d28e2c`. Keep that evidence separate from the current architecture and
from [physical test results](../../PROGRESS.md).

## Phase gates

Mark a phase verified only after checking its exit criteria against the
integrated tree. Keep the specific remaining work here, including any
deliberate changes to the design. Run independent reviews of the changes
before closing each phase.

| Phase | State | Deliverables and verification |
|---|---|---|
| 0 | In progress | Register omitted cases, check minimum Python and test inventory. Reproduce and fix selection, input validation, job lifetime, storage, session projection, Auto and feedback failures. Run all seven suites. |
| 1 | Pending | Separate framing, bus and observation from authorization. Verify targets on the claimed handle. Compare legacy, Apex and native Vader settings across CLI and Qt including lost readback. |
| 2 | Pending | Importable command handlers, explicit effects and exit status, pure legacy edits and shared reads, reset, Apply, Save and guarded Switch copy. Check subprocess output and failure traces. |
| 3 | Pending | Separate native codecs, issues, planning, execution and package storage. Compare byte-exact proposals, recovery, conflict and rollback paths. |
| 4 | Pending | Plain edit sessions, scoped jobs, Qt coordinators, editor projections and discard behavior. Run pure, Qt, Kirigami and static checks. |
| 5 | Pending | Verify locked preferences, reviewed packages, raw macro choice, screen handover and dock catalog and updates. |
| 6 | Pending | Exercise Auto, relay and renderer ownership, control events, failure and timing contracts. Compare synthetic streams and run Go checks. |
| 7 | Pending | Consolidate host setup and packaging, smoke-test installed trees, remove retired paths, enforce imports and types, prove all three extension exercises. |

## Verification scope

Use isolated fakes and mock buses with real devices hidden. No controller
writes, host service changes or hardware acceptance are part of these runs.
In particular, keep base Apex 6 and native Vader qualification distinct
from physical Pro testing. Never retry a whole mutation after ambiguous
dispatch. Keep the previous file formats readable.

## Implementation log

- Started on `architecture/migration` from the reviewed Vader branch.
  Preserved the supplied plan, review and links as the baseline.
