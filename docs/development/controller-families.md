# Controller families

The [desktop migration](gpa6-desktop.md) and [GPA6 session](gpa6-session.md)
record the first follow-ups to this driver pass. The latest measurements
and firmware checks are in [family convergence](family-convergence.md).
Both desktop adapters
now use one GPA6 editor, navigation flow and profile library.

This continues the [architecture migration](architecture-progress.md) from
`2b3255c`. Keep one implementation of each configuration operation per
protocol family. A firmware change can move the same product to another
family. Resolve the driver with the observed protocol, build and device
identity, then recheck on the claimed handle before effects.

## Review and scope

The initial desktop trace followed an external profile change, polled,
reloaded, selected another slot, edited and saved a mapping, then edited
and saved lighting. Two runs per fixture gave identical distinct Python
lines. These are intersections divided by unions of executed lines under
`flydigi/` and `gui/`, excluding mocks, startup, shutdown and QML. Exclusive
lines include legitimate differences in inputs and hardware. This measures
the sample, not the amount of duplicate code in the repository.

| Mock pair | All sampled paths | GUI Python |
|---|---:|---:|
| Apex 5 and legacy Vader 5 Pro | 94.1% | 99.7% |
| Phantom Blade Zero and Apex 6 Pro | 91.9% | 100% |
| Phantom Blade Zero and GPA6 Vader 5 Pro | 34.3% | 21.3% |
| Apex 6 Pro and GPA6 Vader 5 Pro | 39.8% | 21.3% |

Legacy already shares most operations. Saving either editor on both mocks
could commit an unseen change in the other editor. GPA6 already shares
mapping editors, codecs and a rollback journal. Separate drivers and
desktop sessions allowed different last checks at Save, handling of a
return to a dirty slot and recovery policies. The Pro mock acknowledged
Save with stale lighting in cases where Vader detected the change. An
Apex mock with an unknown global format also accepted a slot switch.

## Design constraints

- **LegacyPad** owns exact raw banks, passive 161, selecting reads,
  Apply, whole-bank Save and recovery. Apex 5 and legacy Vader supply
  actual control differences. Resolve macro storage from the layout.
  [Both measured builds](../protocol/profiles.md#apex-5-firmware-replay)
  page lighting with the profile. The original plan's global Apex 5
  lighting assumption is obsolete.
- **Gpa6Pad** owns the active snapshot, guarded switch, write lifecycle,
  verification and recovery boundaries. Apex 6 includes base and Pro
  capabilities. GPA6 Vader keeps its restricted receiver and exact
  qualification. Keep separate loaders, actuator rules and package scopes.
- Preserve the original full identity, selection generation and caller
  intent. Never retry ambiguous mutations. A post-dispatch problem must
  remain visible even after an apparently successful passive poll.
  RAM verification cannot establish durable flash contents.
- Keep the implementation Qt-free below desktop adapters. Preserve CLI
  entry points, existing files and separate live feedback and screen
  lifetimes. Add a variant by supplying evidence and narrow operations.
  Run the same behavior tests across the qualified variants.

## Implementation record

Independent workstreams have focused gates before integration. Keep
the verification record here and run the [full checks](testing.md)
on the integrated branch. Firmware acceptance is local only.

| Gate | State | Evidence |
|---|---|---|
| Baseline and review | Verified | Five mock fixtures, 12 existing tests and 13 injected cases. No hardware access. |
| Legacy family and combined Save | Verified | Both models and both edit directions. The isolated index passed 75 focused cases, 42 Vader checks and 695 mapping assertions. |
| Legacy cancellation and capabilities | Verified | Both models stopped before selecting reads on retirement. Shared trigger travel, separate force gates. 14 legacy cases and 35 shell checks. |
| GPA6 family and switch | Verified | Both adapters reject stale or unsupported globals. Check all blocks after backup and check state and UID inside the final selection boundary. |
| GPA6 writes and Save | Verified | 238 tests on the isolated index, including late state changes, the A4 abort path, rollback and ambiguous Save. An independent review caught a shortcut during the build query. A1 now follows that query. |
| Desktop shortcut handling | Verified | 117 session and model tests, 18 shell checks. Follow clean shortcuts and recheck dirty drafts on return. Conflicts wait for explicit action. Repeated on all four GPA6 mock variants. |
| Settings recovery | Verified | 124 focused cases on the isolated index. A dropped A0 response followed by a failed rollback now locks every editor on the original UID. A complete read including valid global RAM is required. |
| Desktop write policy | Verified | 148 tests and 62 shell checks. Rejected cross-editor changes and expired approvals across four variants. Lighting Apply preserves unrelated XMUL even when Save would require migration. |
| Receiver polling | Verified | 84 checks. A peer replacing the selected UID receives no approval. A failed poll retires permission to discard drafts. |
| Independent review | Verified | Lost status replies, reentrant Qt actions, an old Vader picker and an unverified global rollback all have regression coverage. |
| Integration | Verified | All seven suites, static checks and local firmware acceptance passed. No physical devices used. |

### Integrated verification

The final implementation at `4eed890` passed the 70 backend scripts
and 184 QML cases. The archive omits two local monitor fixtures. Both
checks passed separately with the local extracts. Two desktop tests still
expected the old status sequence. Updating both expectations to require
the final UID read in `599b374` gave 375 model tests, 936 model assertions
and 527 shell checks passing. No production code changed after `4eed890`.

Audio, voice and staged installation passed, along with Python 3.9
imports and help, strict typing of 75 files, QML type generation and
lint, workflow lint, REUSE and packaging version checks.
[Local firmware acceptance](testing.md) passed for Apex 5 7.0.4.5,
legacy and GPA6 Vader 5 Pro (7.1.5.4 and 7.2.2.8), and Apex 6 family
9.0.8.6 on simulated base and Pro boards. Physical reconnect, flash
retention, playback and actuator behavior still need hardware retests.

## What changed in the sampled paths

The same five fixtures and actions ran twice at `4eed890` with identical
line sets across runs. The original Apex fixture was the Pro Phantom
Blade Zero (152, 9.0.4.1). Keep that fixture for a comparable trace.
The [contract tests](../../tests/test_gpa6_family.py) additionally run a
synthetic base 149. The other fixtures were Apex 5 7.0.4.5, Vader 5 Pro
7.1.5.4 and 7.2.2.8, and Apex 6 Pro 150 on 9.0.8.6.

| Mock pair | All sampled paths | GUI Python | Driver Python |
|---|---:|---:|---:|
| Apex 5 and legacy Vader 5 Pro | 93.8% | 99.7% | 84.5% |
| Phantom Blade Zero and Apex 6 Pro | 92.4% | 100% | 98.4% |
| Phantom Blade Zero and GPA6 Vader 5 Pro | 37.9% | 21.8% | 37.9% |
| Apex 6 Pro and GPA6 Vader 5 Pro | 43.5% | 21.8% | 39.0% |

For Pro 150 and GPA6 Vader the drivers went from 58 shared lines out
of 384 to 178 out of 456. They now share 75 of the 76 exercised lines
in `Gpa6Pad` and all 42 in the journal. The GUI overlap changed little.
At this checkpoint Apex coordinated separate profile and lighting
models. Only Vader maintained one four-block draft. The [edit session](../../flydigi/domain/sessions.py)
and [navigation reviews](../../gui/navigation.py) own common decisions.
The trace calls the editors directly and excludes QML confirmations.

## Extension and regression checks

- Choose the family from the verified protocol. Handle format changes
  inside the codec or planner. Keep model-specific command permissions
  in the concrete driver. An additional SKU can use existing operations
  when its capabilities and layout support them.
- For legacy, extend [bank and Save checks](../../tests/test_legacy_family.py)
  and [the paired desktop test](../../tests/test_legacy_family_gui.py).
  Cover a change to the other domain both before and after staging.
- For GPA6, exercise [selection](../../tests/test_gpa6_family.py),
  [writes](../../tests/test_gpa6_write.py), [external shortcuts](../../tests/test_gpa6_session_gui.py)
  and [desktop confirmation and recovery](../../tests/test_gpa6_desktop_gui.py).
  Test unsupported layouts and identity changes as well as a working pad.
  Keep firmware images and acceptance reports outside Git and CI.
