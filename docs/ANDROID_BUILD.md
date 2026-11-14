# Android JNI on macOS / Linux

Use Python 3.9+, pinned Rust/Cargo 1.97.1, Android NDK 27.0.12077973,
CMake and Ninja. Install the four Rust standard-library targets explicitly:
`aarch64-linux-android`, `armv7-linux-androideabi`, `i686-linux-android`,
`x86_64-linux-android`. Tool and dependency installation is separate from building;
the driver uses the selected Cargo cache offline and does not change system PATH.

```sh
python3 scripts/build_android.py \
  --source-root /absolute/clean/core \
  --cargo /absolute/rust-1.97.1/toolchain/bin/cargo \
  --cargo-home /absolute/rust-1.97.1/cargo-home \
  --ndk /absolute/android-sdk/ndk/27.0.12077973 \
  --cmake /absolute/bin/cmake \
  --ninja /absolute/bin/ninja \
  --output /absolute/cache/new-android-build
```

The source must be a clean Git checkout. `--development` permits dirty local
sources and records that state; it cannot produce a clean release lock. Output
must be new and outside the checkout. The script builds all four ABI libraries
with API 26, checks every ELF LOAD segment for at least 16 KiB alignment, and
requires a defined public `JNI_OnLoad` export. CMake selects `.cmd` / `.exe` host
tools only on Windows; macOS and Linux use extensionless tools.

`--cmake-project` can select an explicit separate host-tool adapter when the
compiled core checkout predates this driver. Its JNI C++ must be byte-identical
to the selected source. Source revision, dirty state, before/after source hashes,
CMake/JNI hashes, exact driver, tool versions, ELF reports and library hashes stay
in the output. The adapter is not falsely attributed to the core revision.

`android-build-info.json` describes **four Android libraries only**. It must not
replace the application's `terminal-core.lock.json`, which pins Windows plus all
four Android libraries together. Build the Windows DLL from the same exact core
source, verify all five files, and update binaries and the five-library lock
together. Retain matching Corresponding Source and build materials before any
external distribution; a lock or private repository link alone is insufficient.

Run host-tool and malformed-ELF checks with
`python3 scripts/test_android_host_tools.py`. Compilation and static ELF checks
do not prove JNI execution: run the application instrumentation suite on an
Android device/emulator. Runtime evidence on one ABI does not cover the others.
