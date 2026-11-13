# DEC private cursor blink mode 12

2026-11-13. This change fixes the reported Android mirror failure for the exact
six-byte `ESC[?12l` sequence (`1B 5B 3F 31 32 6C`). It is a terminal-output
compatibility fix, independent of Relay, leases, or a shell's process lifetime.

`DECSET 12` (`CSI ? 12 h`) enables cursor blinking and `DECRST 12`
(`CSI ? 12 l`) disables it. They update the existing terminal-level
`cursor_blinking` state while retaining the shape selected by `DECSCUSR`.
`DECRQM 12` reports this same state, and cursor-style `DECRQSS` replies continue
to derive from the same shape/blinking pair. Existing Render V4 and snapshot
fields already carry it, so no C ABI, JNI signature, header, snapshot version,
or application-side filter is added.

The core tests cover event 63 and continued output, every byte split of both
sequences with all seven cursor-style selections, existing snapshot round trips,
query replies, repeated switches, reset, multi-parameter lists and rejection of
an unrelated unknown parameter. Unsupported modes continue to fail closed and
retain the rejected parameter in diagnostics; this is not a blanket ignore.
C ABI tests cover `tl_terminal_create_v4`, output, Render V4 shape/blink bytes,
query effects, checkpoint restore and continued output. `scripts/cursor_blink_smoke.c`
can also link against an explicitly selected native library for a real C-consumer
check, without opening a user terminal or running a command.

The reported diagnostic embeds revision `e6e849...` with `source_dirty=true`.
That revision is not the current application's binary-lock identity. The source
fix alone does not replace installed Android or Windows libraries. Obtain a
matched Windows DLL/four-ABI Android export using the existing core build/import
contract, retain truthful source revision/dirty status and all hashes, then
rebuild the affected clients. Do not relabel an old DLL as part of a new export,
remove an application's artifact gate, or hide the diagnostic to simulate a fix.
See the application-side validation report for actual build/test and delivery
status; native host checks are not Android-device acceptance.
