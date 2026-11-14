# macOS native terminal-core build

`python3 scripts/build_macos.py` builds `termlink-terminal-ffi` as a macOS
`libtermlink_terminal_ffi.dylib`. It exports committed `HEAD` with `git archive`
into new local storage, then runs pinned Rust 1.97.1 workspace tests and offline
Release builds. Working-tree README edits are excluded from that source export.
No Rust/C ABI changes, iOS slices, or application source are involved.

Run on macOS with Python 3.9+, Xcode command-line tools, the exact Rust/Cargo
1.97.1 toolchain, and an already populated Cargo cache. All four paths must be
absolute; the output must not exist, must be outside the repository and must not
be on `/Volumes`. The driver never installs targets or downloads dependencies.

```sh
python3 /absolute/core/scripts/build_macos.py \
  --source-root /absolute/core \
  --cargo /absolute/rust-1.97.1/toolchain/bin/cargo \
  --cargo-home /absolute/rust-1.97.1/cargo-home \
  --sdk-root /absolute/installed/MacOSX26.5.sdk \
  --output-root /absolute/local-cache/new-macos-build
```

Only installed macOS standard-library targets are built: `aarch64-apple-darwin`
(`osx-arm64`) and, when present, `x86_64-apple-darwin` (`osx-x64`). Missing x64 std
is recorded as skipped; an iOS simulator std or binary never substitutes for it.
The host's macOS std is mandatory. Release dylibs use the `ld64.lld` shipped
with Rust 1.97.1; its exact version/path/hash is recorded. `--sdk-root` selects an
already installed SDK compatible with this pinned LLVM/TAPI reader. Without it,
the current `xcrun` SDK is used. An unsupported newer SDK fails rather than being
rewritten, downloaded or silently substituted. On the 2026-11-03 workstation,
Apple ld 27106.1 emitted a Rust dylib with a LINKEDIT string pool its C consumer
rejected, and LLVM 22.1.6 could not parse SDK 27.x `arm64e.x1` TAPI entries. The
validated combination is pinned Rust/LLD with the existing macOS 26.5 SDK,
followed by a real C consumer linked with Apple clang/ld. Minimum deployment
version is 13.0 and is
checked in each Mach-O binary, along with architecture and all exported public
header symbols. The install name is `@rpath/libtermlink_terminal_ffi.dylib`, set during linking
and checked without post-link load-command edits. A local ad-hoc signature and
signature verification follow; these artifacts have no Developer ID signature
or notarization.

The host C smoke uses the exported header and dynamically links the packaged
dylib. Active assertions verify ABI/layout, legacy and graphics/Unicode16
creation, VT/UTF-8/title handling, exact ordered DSR/CPR replies, resize,
export/import snapshots with identical render frames, and Ctrl+C input encoding.
Other installed architectures receive a C compile/link check, but are not run
through Rosetta automatically. Build/test logs are retained under `logs/`.

Library metadata uses the application architecture labels `arm64` and `x64`;
Mach-O checks and clang still use `arm64` and `x86_64`. A cross-built x64 library
keeps `smoke_executed=false` until it has actually run on a matching host. The
application packaging gate continues to reject an unexecuted architecture.

The output includes:

- `native/terminal-core/macos/osx-arm64/libtermlink_terminal_ffi.dylib`, and x64
  only when its target was available.
- `native/terminal-core/macos/include/termlink_terminal.h` from committed source.
- `native/terminal-core/macos/licenses/`, including GPL-3.0-only `LICENSE`,
  project `NOTICE`, Unicode and pinned Rust dependency notices.
- `terminal-core.macos.lock.json`, independent schema 2 metadata with repository,
  revision, clean archived-source provenance, toolchain, target, architecture,
  crate version, ABI, minimum OS, and each library's exact size/SHA-256.
- `build-info.json`, full exported file inventory and tool/test evidence.
- `terminal-core-source.tar`, the exact committed source, and separately hashed
  `build-materials/build_macos.py` plus `macos_core_smoke.c`. A new uncommitted
  driver is never falsely attributed to the source revision being compiled.

`source_dirty=false` means the compiled Rust/header tree came exclusively from
committed `HEAD`; it does not assert that the original Git working tree was
clean. A before/after fingerprint rejects mutation of the extracted source.
The lock format is a proposal for a dedicated macOS consumer: the application
must verify it and import binaries explicitly. The driver does not write any
application lock, change existing Windows/Android/iOS pins, install an app,
start a service, publish, or push Git changes.

Run the pure driver checks with `python3 scripts/test_build_macos.py`. To share
or distribute binaries, retain matching Corresponding Source and these build
materials, and satisfy GPLv3 and bundled third-party notices. A private or
unavailable repository URL alone does not supply Corresponding Source. Local
smoke success does not establish physical Intel execution, macOS 13 execution,
shipping signature/notarization, managed binding, or Relay acceptance.
