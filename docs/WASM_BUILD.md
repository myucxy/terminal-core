# Browser WebAssembly build

From the core repository root, install the pinned Rust target, fetch the locked dependencies, then build and run the smoke test. The test was verified with Node 26.13.0 and uses only built-in modules.

```sh
rustup toolchain install 1.97.1 --profile minimal --component rustfmt --component clippy
rustup target add wasm32-unknown-unknown --toolchain 1.97.1
cargo +1.97.1 fetch --locked --target wasm32-unknown-unknown
cargo +1.97.1 build --locked --offline -p termlink-terminal-ffi \
  --target wasm32-unknown-unknown --profile wasm-release
node scripts/wasm_smoke.mjs
```

The module is `target/wasm32-unknown-unknown/wasm-release/termlink_terminal_ffi.wasm`. With a custom Cargo target directory, pass the module path as the first argument to `scripts/wasm_smoke.mjs`. Keep the generated binary under the ignored build directory and record the source revision, local diff, `Cargo.lock` and artifact SHA-256 when handing it off.

## JavaScript ABI

Instantiate with an empty import object and access the exported `memory`. Use little-endian `DataView` operations, unsigned `u32` memory offsets (`>>> 0` on returned pointers), and `BigInt` for `u64` fields and arguments. Recreate typed array and view objects after calls that can grow WebAssembly memory.

`tl_terminal_wasm_alloc(byte_len)` returns zeroed, 8-byte aligned scratch memory, or zero on failure. `tl_terminal_wasm_free(pointer)` takes the allocation's base pointer and returns `TL_STATUS_OK` for zero or a successful free, and `TL_STATUS_INVALID_ARGUMENT` for a pointer outside the live scratch allocation table. A pointer can be reused after freeing, so only retain it while you own the allocation.

Initialize the ABI version to `1`, obtain sizes from the `tl_terminal_*_struct_size()` exports, and keep reserved fields and pointer padding zero.

| Struct | Size | Field offsets in bytes |
| --- | ---: | --- |
| `TlTerminalConfigV1` | 40 | `abi_version` 0, `struct_size` 4, `columns` 8, `rows` 12, `initial_source_sequence` (`u64`) 16, reserved 24–39 |
| `TlTerminalEvent` | 56 | `abi_version` 0, `struct_size` 4, `source_sequence` (`u64`) 8, `kind` 16, reserved 20, `data` (pointer) 24, zero padding 28, `data_len` (`u64`) 32, `columns` 40, `rows` 44, `advance_micros` (`u64`) 48 |
| `TlTerminalBuffer` | 24 | `abi_version` 0, `struct_size` 4, `data` (pointer) 8, zero padding 12, `len` (`u64`) 16 |

1. Allocate a zeroed four-byte handle slot and call `tl_terminal_create(config, slot)`. Read the pointer from the slot after success. Destroy it with `tl_terminal_destroy`.
2. For each PTY output chunk, set `kind = 1`, `source_sequence`, `data` and `data_len`, then call `tl_terminal_apply_event`. The first sequence equals `initial_source_sequence`. Advance it once per accepted event. Output bytes are borrowed for the call.
3. Call `tl_terminal_checkpoint_begin(terminal, slot)` with an empty handle slot. If the core reports an incomplete sequence or deferred presentation, keep the previous frame and retry after applying more source events. Export the screen with `tl_terminal_checkpoint_export_render_frame_v5(checkpoint, 0, out)` and destroy the checkpoint with `tl_terminal_checkpoint_destroy`. The buffer descriptor must start with `data = 0` and `len = 0`. Copy the payload bytes before `tl_terminal_buffer_free(out)` releases them. Free the descriptor itself with `tl_terminal_wasm_free`.

Render Frame V5 starts with a 64-byte header and a nested V4 text frame at byte 64. The V5 header holds `TLRFRM5\0` at byte 0, `u16` version and header size at 8 and 10, `u32` total bytes at 12, `u64` revision at 16, `u32` columns and rows at 24 and 28, and `u32` V4 text length at 32. The [graphics wire format](../GRAPHICS_RESOURCE_CONTRACT_20261010.md#render-v5-开发帧) describes the remaining fields. `scripts/wasm_smoke.mjs` shows how to read a V4 grapheme and cell from the text section and verifies UTF-8 split across PTY chunks, CSI erase, and cursor placement.

The `wasm-release` profile uses Rust's prebuilt aborting WASM standard library. If a call traps, discard the instance and its handles. The clock-backed `tl_terminal_history_*` operations require a browser clock adapter. The native release profile uses panic unwinding.
