# Readline mode 1034 and fixed UTF-8 Meta input

The observed macOS /bin/sh startup writes CSI ? 1034 h. This is xterm's
eightBitInput request, recognized by Readline's enable-meta-key behavior.

TermLink's legacy input contract already uses UTF-8 characters and an ESC prefix
for Alt/Meta. It does not negotiate a locale-dependent eight-bit keyboard path.
The core now recognizes only private mode 1034 h/l while retaining that fixed
policy, and DECRQM 1034 accurately reports 4 (permanently reset), not a mutable
on/off bit. This is comparable to xterm's configured eightBitMeta=never policy;
it does not claim to implement dynamically enabled eight-bit Meta input.

No new terminal state, snapshot field/version, C ABI or JNI binding is introduced.
Snapshots before/after a mode-only request at the same source position remain
identical. Enhanced keyboard protocols retain their existing precedence.
Unknown private parameters still fail closed and preserve diagnostics.

Tests cover both set/reset requests, all chunk boundaries, retained UTF-8 and
ESC-prefixed Alt/Meta encoding, query replies, snapshot restore, reset, mixed
known/unknown mode lists and the C ABI. Actual PTY/Relay testing remains a
separate consumer acceptance step, with every library's true source identity.

Primary specifications:
- https://invisible-island.net/xterm/ctlseqs/ctlseqs.html (DECSET/DECRST 1034, DECRQM)
- https://invisible-island.net/xterm/manpage/xterm.html (eightBitMeta never, ESC prefix policy)
- https://www.gnu.org/software/bash/manual/html_node/Readline-Init-File-Syntax.html (enable-meta-key)

No protocol bytes are filtered by the application, and unsupported unrelated
modes are not turned into silent success.
