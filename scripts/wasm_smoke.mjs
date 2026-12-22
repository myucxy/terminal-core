import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const path = process.argv[2] ?? 'target/wasm32-unknown-unknown/wasm-release/termlink_terminal_ffi.wasm';
const module = await WebAssembly.compile(await readFile(path));
assert.deepEqual(WebAssembly.Module.imports(module), []);
const { exports: ffi } = await WebAssembly.instantiate(module);
const decoder = new TextDecoder();
const view = (pointer) => new DataView(ffi.memory.buffer, pointer);
const abi = ffi.tl_terminal_abi_version();
const ok = (status) => assert.equal(status, 0);
const scratch = [];

function allocate(length) {
  const pointer = ffi.tl_terminal_wasm_alloc(length) >>> 0;
  assert.notEqual(pointer, 0);
  scratch.push(pointer);
  assert.equal(pointer % 8, 0);
  assert(new Uint8Array(ffi.memory.buffer, pointer, length).every((byte) => byte === 0));
  return pointer;
}

function structure(size, expectedSize) {
  assert.equal(size, expectedSize);
  const pointer = allocate(size);
  view(pointer).setUint32(0, abi, true);
  view(pointer).setUint32(4, size, true);
  return pointer;
}

assert.equal(abi, 1);
assert.equal(ffi.tl_terminal_wasm_alloc(0), 0);
assert.equal(ffi.tl_terminal_wasm_alloc(0xffffffff), 0);
ok(ffi.tl_terminal_wasm_free(0));

let terminal = 0;
let checkpoint = 0;
let frame = 0;
try {
  const config = structure(ffi.tl_terminal_config_v1_struct_size(), 40);
  const event = structure(ffi.tl_terminal_event_struct_size(), 56);
  frame = structure(ffi.tl_terminal_buffer_struct_size(), 24);
  const handle = allocate(4);
  const output = new TextEncoder().encode('erase-me\x1b[2J\x1b[2;3Hé\x1b[1;1H界');
  const input = allocate(output.length);
  new Uint8Array(ffi.memory.buffer, input, output.length).set(output);
  assert.equal(ffi.tl_terminal_wasm_free(input + 1), 2);

  view(config).setUint32(8, 12, true); // columns
  view(config).setUint32(12, 3, true); // rows
  view(config).setBigUint64(16, 1n, true); // initial sequence
  ok(ffi.tl_terminal_create(config, handle));
  terminal = view(handle).getUint32(0, true);
  assert.notEqual(terminal, 0);
  view(handle).setUint32(0, 0, true);

  const split = output.length - 1; // Split the last UTF-8 character across events.
  for (const [sequence, offset, length] of [[1n, 0, split], [2n, split, 1]]) {
    view(event).setBigUint64(8, sequence, true);
    view(event).setUint32(16, 1, true); // TL_EVENT_OUTPUT
    view(event).setUint32(24, input + offset, true);
    view(event).setBigUint64(32, BigInt(length), true);
    ok(ffi.tl_terminal_apply_event(terminal, event));
  }

  ok(ffi.tl_terminal_checkpoint_begin(terminal, handle));
  checkpoint = view(handle).getUint32(0, true);
  assert.notEqual(checkpoint, 0);
  ok(ffi.tl_terminal_checkpoint_export_render_frame_v5(checkpoint, 0, frame));
  const data = view(frame).getUint32(8, true);
  const length = Number(view(frame).getBigUint64(16, true));
  assert.equal(ffi.tl_terminal_wasm_free(data), 2);
  const bytes = new Uint8Array(ffi.memory.buffer, data, length).slice();
  ok(ffi.tl_terminal_buffer_free(frame));
  assert.equal(view(frame).getUint32(8, true), 0);
  assert.equal(view(frame).getBigUint64(16, true), 0n);

  const render = new DataView(bytes.buffer);
  assert.equal(decoder.decode(bytes.subarray(0, 8)), 'TLRFRM5\0');
  assert.equal(render.getUint32(12, true), bytes.length);
  assert.equal(render.getBigUint64(16, true), 3n);
  assert.equal(render.getUint32(24, true), 12);
  assert.equal(render.getUint32(28, true), 3);

  // Read the cells from the V4 text section nested in the V5 frame.
  const text = bytes.subarray(64, 64 + render.getUint32(32, true));
  const v4 = new DataView(text.buffer, text.byteOffset, text.byteLength);
  assert.equal(decoder.decode(text.subarray(0, 8)), 'TLRFRM4\0');
  const section = (tag) => v4.getUint32(96 + (tag - 1) * 24 + 8, true);
  const graphemes = section(1);
  const rows = section(5);
  const cells = rows + 8 + 3 * v4.getUint32(rows, true);
  const cellSize = v4.getUint32(rows + 4, true);
  function cellText(row, column) {
    const id = v4.getUint32(cells + (row * 12 + column) * cellSize, true);
    if (id === 0) return null; // Wide glyph continuation.
    const entry = graphemes + (id - 1) * 8;
    const start = graphemes + v4.getUint32(entry, true);
    return decoder.decode(text.subarray(start, start + v4.getUint16(entry + 4, true)));
  }
  assert.equal(cellText(0, 0), '界');
  assert.equal(cellText(0, 1), null);
  assert.equal(cellText(0, 2), ' '); // CSI 2 J erased the earlier text.
  assert.equal(cellText(1, 2), 'é');
} finally {
  if (frame && view(frame).getUint32(8, true)) ok(ffi.tl_terminal_buffer_free(frame));
  if (checkpoint) ffi.tl_terminal_checkpoint_destroy(checkpoint);
  if (terminal) ffi.tl_terminal_destroy(terminal);
  for (const pointer of scratch.reverse()) {
    ok(ffi.tl_terminal_wasm_free(pointer));
    assert.equal(ffi.tl_terminal_wasm_free(pointer), 2);
  }
}

console.log('WASM terminal C ABI smoke passed (UTF-8, CSI, Render Frame V5, buffer ownership).');
