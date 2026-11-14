#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Export clean HEAD, test and build macOS terminal-core cdylibs entirely offline."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
from typing import Dict, List

TOOLCHAIN = "1.97.1"
MINIMUM_MACOS = "13.0"
REPOSITORY = "git@github.com:myucxy/terminal-core.git"
LIBRARY = "libtermlink_terminal_ffi.dylib"
TARGETS = {"aarch64-apple-darwin": ("osx-arm64", "arm64"),
           "x86_64-apple-darwin": ("osx-x64", "x86_64")}
XCRUN = "/usr/bin/xcrun"

# Kept in the driver so the exact assertion-enabled behavioral test is exported
# beside the clean Rust source; it is not attributed to the archived revision.
SMOKE = r'''/* SPDX-License-Identifier: GPL-3.0-only */
#include "termlink_terminal.h"
#ifdef NDEBUG
#error The behavioral smoke requires active assertions.
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>
static TlTerminalBuffer empty_buffer(void) {
    TlTerminalBuffer b = {0}; b.abi_version=TL_TERMINAL_ABI_VERSION; b.struct_size=sizeof(b); return b;
}
static unsigned u32(const uint8_t *p) {
    return (unsigned)p[0] | (unsigned)p[1]<<8 | (unsigned)p[2]<<16 | (unsigned)p[3]<<24;
}
static uint64_t u64(const uint8_t *p) { return (uint64_t)u32(p) | (uint64_t)u32(p+4)<<32; }
static int contains(const TlTerminalBuffer *b,const char *s,size_t n) {
    for(uint64_t i=0;i+n<=b->len;i++) if(memcmp(b->data+i,s,n)==0)return 1; return 0;
}
static TlTerminalEvent event(uint64_t sequence,unsigned kind) {
    TlTerminalEvent e={0};e.abi_version=TL_TERMINAL_ABI_VERSION;e.struct_size=sizeof(e);
    e.source_sequence=sequence;e.kind=kind;return e;
}
static void exercise(int graphics) {
    TlTerminalConfigV4 c={0};c.abi_version=TL_TERMINAL_ABI_VERSION;c.struct_size=sizeof(c);
    c.columns=80;c.rows=24;c.initial_source_sequence=1;c.history_capacity_rows=128;
    c.output_profile=TL_OUTPUT_PROFILE_UTF8;c.width_profile=graphics?TL_WIDTH_PROFILE_UNICODE_16:TL_WIDTH_PROFILE_LEGACY_V1;
    TlTerminal *terminal=NULL;
    assert((graphics?tl_terminal_create_graphics_v1(&c,&terminal):tl_terminal_create_v4(&c,&terminal))==TL_STATUS_OK);
    assert(terminal!=NULL);
    const uint8_t vt[]="\x1b]2;macos-cdylib-smoke\a\x1b[31mTermLink macOS\x1b[0m\r\n\xe4\xb8\xad\xe6\x96\x87";
    TlTerminalEvent output=event(1,TL_EVENT_OUTPUT);output.data=vt;output.data_len=sizeof(vt)-1;
    assert(tl_terminal_apply_event(terminal,&output)==TL_STATUS_OK);
    const uint8_t query[]="\x1b[1;1H\x1b[5n\x1b[6n";
    TlTerminalEvent probe=event(2,TL_EVENT_OUTPUT);probe.data=query;probe.data_len=sizeof(query)-1;
    TlTerminalBuffer replies=empty_buffer();
    assert(tl_terminal_apply_event_with_host_effects_v1(terminal,&probe,&replies)==TL_STATUS_OK);
    assert(replies.len>=144 && memcmp(replies.data,"TLHEF1\0\0",8)==0 && u32(replies.data+16)==2);
    const char *expected[]={"\x1b[0n","\x1b[1;1R"};
    for(unsigned i=0;i<2;i++) {
        const uint8_t *r=replies.data+64+i*40;uint64_t at=u64(r+24);unsigned len=u32(r+32);
        assert(u32(r)==1 && u64(r+8)==2 && len==strlen(expected[i]));
        assert(at<=replies.len && len<=replies.len-at && memcmp(replies.data+at,expected[i],len)==0);
    }
    tl_terminal_buffer_free(&replies);
    TlTerminalEvent resize=event(3,TL_EVENT_RESIZE);resize.columns=100;resize.rows=30;
    assert(tl_terminal_apply_event(terminal,&resize)==TL_STATUS_OK);
    TlTerminalCheckpoint *checkpoint=NULL;assert(tl_terminal_checkpoint_begin(terminal,&checkpoint)==TL_STATUS_OK);
    TlTerminalCheckpointInfo info={0};info.abi_version=TL_TERMINAL_ABI_VERSION;info.struct_size=sizeof(info);
    assert(tl_terminal_checkpoint_get_info(checkpoint,&info)==TL_STATUS_OK && info.next_source_sequence==4);
    TlTerminalBuffer frame=empty_buffer(),snapshot=empty_buffer();
    assert((graphics?tl_terminal_checkpoint_export_render_frame_v5(checkpoint,0,&frame):
        tl_terminal_checkpoint_export_render_frame_v4(checkpoint,TL_RENDER_FRAME_V4_MAX_BYTES,&frame))==TL_STATUS_OK);
    assert(frame.len>96 && memcmp(frame.data,graphics?"TLRFRM5\0":"TLRFRM4\0",8)==0);
    if(!graphics)assert(u32(frame.data+40)==100 && u32(frame.data+44)==30);
    assert(contains(&frame,"macos-cdylib-smoke",18) && contains(&frame,"\xe4\xb8\xad",3));
    assert((graphics?tl_terminal_checkpoint_export_snapshot_graphics_v1(checkpoint,&snapshot):
        tl_terminal_checkpoint_export_snapshot(checkpoint,&snapshot))==TL_STATUS_OK);
    TlTerminal *restored=NULL;
    assert((graphics?tl_terminal_import_snapshot_graphics_v1(snapshot.data,snapshot.len,&restored):
        tl_terminal_import_snapshot(snapshot.data,snapshot.len,&restored))==TL_STATUS_OK && restored!=NULL);
    TlTerminalCheckpoint *again=NULL;assert(tl_terminal_checkpoint_begin(restored,&again)==TL_STATUS_OK);
    TlTerminalBuffer restored_frame=empty_buffer();
    assert((graphics?tl_terminal_checkpoint_export_render_frame_v5(again,0,&restored_frame):
        tl_terminal_checkpoint_export_render_frame_v4(again,TL_RENDER_FRAME_V4_MAX_BYTES,&restored_frame))==TL_STATUS_OK);
    assert(frame.len==restored_frame.len && memcmp(frame.data,restored_frame.data,(size_t)frame.len)==0);
    TlTerminalInputV1 key={0};key.abi_version=TL_TERMINAL_ABI_VERSION;key.struct_size=sizeof(key);
    key.kind=TL_INPUT_KIND_KEY;key.key=TL_INPUT_KEY_CHARACTER;key.character='c';key.modifiers=TL_INPUT_MODIFIER_CONTROL;
    TlTerminalBuffer input=empty_buffer();assert(tl_terminal_encode_input_v1(restored,&key,&input)==TL_STATUS_OK);
    assert(input.len==1 && input.data[0]==3);tl_terminal_buffer_free(&input);
    printf("PASS macOS %s: ABI, VT/UTF-8/title, ordered DSR/CPR replies, resize, exact snapshot/frame roundtrip, Ctrl+C input\n",graphics?"graphics/Unicode16":"legacy");
    tl_terminal_buffer_free(&restored_frame);tl_terminal_buffer_free(&frame);tl_terminal_buffer_free(&snapshot);
    tl_terminal_checkpoint_destroy(again);tl_terminal_checkpoint_destroy(checkpoint);
    tl_terminal_destroy(restored);tl_terminal_destroy(terminal);
}
int main(void) {
    assert(tl_terminal_abi_version()==TL_TERMINAL_ABI_VERSION);
    assert(tl_terminal_config_v4_struct_size()==sizeof(TlTerminalConfigV4));
    assert(sizeof(TlTerminalConfigV4)==112 && sizeof(TlTerminalEvent)==56 && sizeof(TlTerminalBuffer)==24);
    exercise(0);exercise(1);return 0;
}
'''


class BuildError(RuntimeError):
    pass


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture(arguments: List[str], source: pathlib.Path, env: Dict[str, str] = None) -> str:
    result = subprocess.run(arguments, cwd=str(source), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise BuildError("Tool validation failed: " + arguments[0])
    return result.stdout.decode("utf-8", errors="replace").strip()


def require_version(value: str, tool: str) -> None:
    if not re.match(r"^" + re.escape(tool) + r" " + re.escape(TOOLCHAIN) + r"(?:\s|$)", value):
        raise BuildError(tool + " must be exactly " + TOOLCHAIN)


def validate_paths(repository: pathlib.Path, output: pathlib.Path) -> None:
    if not repository.is_absolute() or not output.is_absolute():
        raise BuildError("Repository and output paths must be absolute")
    if output.exists() or output.is_symlink():
        raise BuildError("Output must not exist; artifacts are never overwritten")
    if output == repository or repository in output.parents:
        raise BuildError("Build output must be outside the core repository")
    if str(output.resolve()).startswith("/Volumes/"):
        raise BuildError("Build output must use local storage, not a mounted volume")


def validate_members(members: List[tarfile.TarInfo]) -> None:
    seen = set()
    for item in members:
        name = pathlib.PurePosixPath(item.name)
        if name.is_absolute() or not name.parts or any(part in ("", "..", ".") for part in item.name.rstrip("/").split("/")) or \
                not (item.isfile() or item.isdir()) or item.name.casefold() in seen:
            raise BuildError("Unsafe or duplicate path in source archive")
        seen.add(item.name.casefold())


def fingerprint(source: pathlib.Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise BuildError("Source links are not allowed")
        if path.is_file():
            name = path.relative_to(source).as_posix().encode("utf-8")
            digest.update(len(name).to_bytes(8, "big"))
            digest.update(name)
            digest.update(bytes.fromhex(sha256(path)))
    return digest.hexdigest()


def available_targets(toolchain: pathlib.Path) -> List[str]:
    return [target for target in TARGETS if (toolchain / "lib/rustlib" / target / "lib").is_dir()]


def environment(cargo: pathlib.Path, cargo_home: pathlib.Path, sdk: str) -> Dict[str, str]:
    env = dict(os.environ)
    # Do not inherit caller flags that could alter provenance or deployment level.
    for key in [value for value in env if value.startswith("CARGO_PROFILE_")]:
        env.pop(key)
    for key in ("RUSTC_BOOTSTRAP", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER",
                "CARGO_BUILD_RUSTFLAGS", "CARGO_BUILD_TARGET", "CARGO_TARGET_DIR", "DYLD_LIBRARY_PATH",
                "IPHONEOS_DEPLOYMENT_TARGET", "TVOS_DEPLOYMENT_TARGET", "WATCHOS_DEPLOYMENT_TARGET"):
        env.pop(key, None)
    env.update({"PATH": str(cargo.parent) + os.pathsep + env.get("PATH", ""),
                "RUSTC": str(cargo.parent / "rustc"), "CARGO_HOME": str(cargo_home),
                "CARGO_NET_OFFLINE": "true", "MACOSX_DEPLOYMENT_TARGET": MINIMUM_MACOS,
                "SDKROOT": sdk})
    for target in TARGETS:
        prefix = "CARGO_TARGET_" + target.upper().replace("-", "_")
        env[prefix + "_LINKER"] = "/usr/bin/clang"
        env[prefix + "_RUSTFLAGS"] = "-C link-arg=-mmacosx-version-min=" + MINIMUM_MACOS
    return env


def run(arguments: List[str], source: pathlib.Path, env: Dict[str, str], log: pathlib.Path) -> str:
    print("Running: " + " ".join(arguments), flush=True)
    with log.open("xb") as out:
        result = subprocess.run(arguments, cwd=str(source), env=env, stdout=out,
                                stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise BuildError("Build step failed; inspect " + str(log))
    return log.read_text(encoding="utf-8", errors="replace")


def record(path: pathlib.Path, output: pathlib.Path, **metadata) -> dict:
    if path.is_symlink() or not path.is_file():
        raise BuildError("Artifact must be a regular file")
    return dict(path=path.relative_to(output).as_posix(), size=path.stat().st_size,
                sha256=sha256(path), **metadata)


def build(args) -> pathlib.Path:
    if sys.platform != "darwin":
        raise BuildError("A macOS host is required")
    if any(not pathlib.Path(value).is_absolute() for value in
           (args.source_root, args.output_root, args.cargo, args.cargo_home)):
        raise BuildError("All source, output and tool paths must be absolute")
    if args.sdk_root is not None and not pathlib.Path(args.sdk_root).is_absolute():
        raise BuildError("The SDK path must be absolute")
    repository = pathlib.Path(args.source_root).resolve()
    output = pathlib.Path(args.output_root).absolute()
    validate_paths(repository, output)
    cargo = pathlib.Path(args.cargo).resolve()
    cargo_home = pathlib.Path(args.cargo_home).resolve()
    if not cargo.is_file() or not cargo_home.is_dir():
        raise BuildError("Explicit installed Cargo and populated offline Cargo home are required")
    require_version(capture([str(cargo), "--version"], repository), "cargo")
    rustc = cargo.parent / "rustc"
    rust_version = capture([str(rustc), "--version", "--verbose"], repository)
    require_version(rust_version, "rustc")
    top = pathlib.Path(capture(["git", "rev-parse", "--show-toplevel"], repository)).resolve()
    if top != repository:
        raise BuildError("Source must be the independent core Git repository root")
    revision = capture(["git", "rev-parse", "--verify", "HEAD"], repository)
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise BuildError("Invalid core revision")
    targets = available_targets(cargo.parent.parent)
    host = re.search(r"(?m)^host: (\S+)$", rust_version).group(1)
    if host not in targets:
        raise BuildError("Host macOS standard library is missing")
    linker = cargo.parent.parent / "lib/rustlib" / host / "bin/gcc-ld/ld64.lld"
    if not linker.is_file():
        raise BuildError("The pinned Rust toolchain must include ld64.lld")
    linker_version = capture([str(linker), "--version"], repository)
    sdk = str(pathlib.Path(args.sdk_root).resolve()) if args.sdk_root else capture(
        [XCRUN, "--sdk", "macosx", "--show-sdk-path"], repository)
    if not pathlib.Path(sdk).is_dir():
        raise BuildError("The macOS SDK must already be installed")
    env = environment(cargo, cargo_home, sdk)
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    source = output / "source"
    source.mkdir()
    logs = output / "logs"
    logs.mkdir()
    archive = output / "terminal-core-source.tar"
    with archive.open("xb") as out:
        result = subprocess.run(["git", "archive", "--format=tar", revision], cwd=str(repository),
                                stdout=out, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise BuildError("Git archive export failed")
    with tarfile.open(archive, "r:") as tar:
        validate_members(tar.getmembers())
        tar.extractall(source)
    original_fingerprint = fingerprint(source)
    version_match = re.search(r'(?m)^version\s*=\s*"([^"\n]+)"',
                              (source / "crates/termlink-terminal-ffi/Cargo.toml").read_text())
    if version_match is None:
        raise BuildError("Cannot read FFI crate version")
    version = version_match.group(1)
    materials = output / "build-materials"
    materials.mkdir()
    driver = materials / "build_macos.py"
    shutil.copyfile(__file__, driver)
    smoke = materials / "macos_core_smoke.c"
    smoke.write_text(SMOKE, encoding="utf-8")
    export = output / "native/terminal-core/macos"
    include = export / "include"
    include.mkdir(parents=True)
    shutil.copyfile(source / "include/termlink_terminal.h", include / "termlink_terminal.h")
    licenses = export / "licenses"
    licenses.mkdir()
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(source / name, licenses / name)
    shutil.copytree(source / "third_party", licenses / "third_party")
    target_dir = output / "target"
    test_log = run([str(cargo), "test", "--workspace", "--all-targets", "--all-features", "--locked", "--offline",
                    "--target-dir", str(target_dir)], source, env, logs / "host-tests.log")
    test_counts = [int(count) for count in re.findall(r"test result: ok\. ([0-9]+) passed;", test_log)]
    if not test_counts or sum(test_counts) == 0:
        raise BuildError("Rust tests did not report successful test cases")
    libraries = []
    for target in targets:
        rid, arch = TARGETS[target]
        # Use the linker shipped with the pinned Rust toolchain. Current Apple
        # ld can emit a Rust dylib whose LINKEDIT pool its C consumer rejects.
        # Set LC_ID_DYLIB during linking, without post-link load-command edits.
        run([str(cargo), "rustc", "-p", "termlink-terminal-ffi", "--release", "--locked", "--offline",
             "--target", target, "--target-dir", str(target_dir), "--", "-C",
             "link-arg=-Wl,-install_name,@rpath/" + LIBRARY, "-C", "link-arg=-fuse-ld=" + str(linker),
             "-C", "link-arg=-isysroot", "-C", "link-arg=" + sdk], source, env, logs / (target + ".log"))
        destination = export / rid / LIBRARY
        destination.parent.mkdir()
        shutil.copyfile(target_dir / target / "release" / LIBRARY, destination)
        identity = run([XCRUN, "otool", "-D", str(destination)], source, env,
                       logs / (target + "-install-name.log"))
        if identity.splitlines()[-1].strip() != "@rpath/" + LIBRARY:
            raise BuildError("Dylib install name is not portable")
        # Local signature only; this is neither Developer ID nor notarized distribution.
        run(["/usr/bin/codesign", "--force", "--sign", "-", str(destination)], source, env,
            logs / (target + "-adhoc-sign.log"))
        run(["/usr/bin/codesign", "--verify", "--strict", str(destination)], source, env,
            logs / (target + "-signature-check.log"))
        binary_info = run([XCRUN, "vtool", "-show-build", str(destination)], source, env,
                          logs / (target + "-build-version.log"))
        if not re.search(r"\bplatform MACOS\b", binary_info) or not re.search(r"\bminos 13\.0(?:\.0)?\b", binary_info):
            raise BuildError("Dylib platform/minimum OS validation failed")
        actual_arch = run([XCRUN, "lipo", "-archs", str(destination)], source, env,
                          logs / (target + "-architectures.log")).strip()
        if actual_arch != arch:
            raise BuildError("Dylib architecture differs from target")
        exports = run([XCRUN, "nm", "-gjU", str(destination)], source, env,
                      logs / (target + "-exports.log"))
        public_functions = re.findall(r"TL_TERMINAL_API\s+\w+\s+(tl_terminal_\w+)\s*\(",
                                      (include / "termlink_terminal.h").read_text())
        if not public_functions or any("_" + name not in exports.splitlines() for name in public_functions):
            raise BuildError("The dylib does not export every public header function")
        run([XCRUN, "otool", "-L", str(destination)], source, env, logs / (target + "-dependencies.log"))
        executable = output / ("smoke-" + rid)
        run([XCRUN, "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-arch", arch,
             "-mmacosx-version-min=" + MINIMUM_MACOS, "-I", str(include), str(smoke),
             "-L", str(destination.parent), "-ltermlink_terminal_ffi", "-Wl,-rpath," + str(destination.parent),
             "-o", str(executable)], source, env, logs / (target + "-c-link.log"))
        executed = target == host
        if executed:
            run([str(executable)], source, env, logs / (target + "-c-behavior.log"))
        libraries.append(record(destination, output, platform="macos", architecture=rid.removeprefix("osx-"), rid=rid,
                                target=target, crate_version=version, abi_version=1,
                                minimum_os=MINIMUM_MACOS, signing="ad_hoc_local_only",
                                smoke_executed=executed))
    if fingerprint(source) != original_fingerprint:
        raise BuildError("Archived source changed while building")
    artifacts = [record(path, output) for path in sorted(export.rglob("*")) if path.is_file()]
    build_info = dict(schema=2, repository=REPOSITORY, revision=revision, source_dirty=False,
                      source_method="git_archive_HEAD", source_fingerprint=original_fingerprint,
                      rust_toolchain=TOOLCHAIN, rustc_verbose=rust_version, cargo_home=str(cargo_home),
                      sdk=sdk, clang=capture([XCRUN, "clang", "--version"], source),
                      release_linker=dict(path=str(linker), version=linker_version, sha256=sha256(linker)),
                      minimum_macos=MINIMUM_MACOS, crate="termlink-terminal-ffi", crate_version=version,
                      host=host, targets=targets, skipped_targets=[t for t in TARGETS if t not in targets],
                      host_test_cases=sum(test_counts), c_abi_version=1, artifacts=artifacts,
                      driver=record(driver, output), smoke=record(smoke, output),
                      corresponding_source=record(archive, output),
                      distribution="Local development only; no Developer ID signing/notarization or publishing")
    (output / "build-info.json").write_text(json.dumps(build_info, indent=2, ensure_ascii=False) + "\n")
    lock = dict(schema=2, repository=REPOSITORY, revision=revision, source_dirty=False,
                source_method="git_archive_HEAD", rust_toolchain=TOOLCHAIN, platform="macos",
                minimum_os=MINIMUM_MACOS, crate_version=version, abi_version=1,
                licenses="GPL-3.0-only AND Unicode-3.0 AND MIT (see bundled notices)",
                libraries=libraries, artifacts=artifacts,
                source_archive=record(archive, output), driver=record(driver, output),
                build_info=record(output / "build-info.json", output))
    (output / "terminal-core.macos.lock.json").write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
    print("Export: " + str(export), flush=True)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, help="independent core Git repository; only committed HEAD is archived")
    parser.add_argument("--cargo", required=True, help="absolute pinned Cargo executable beside rustc")
    parser.add_argument("--cargo-home", required=True, help="populated offline Cargo home (no network fetch)")
    parser.add_argument("--output-root", required=True, help="new absolute local output directory")
    parser.add_argument("--sdk-root", help="optional absolute installed macOS SDK compatible with pinned ld64.lld")
    try:
        build(parser.parse_args())
        return 0
    except (BuildError, OSError, ValueError) as error:
        print("Build failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
