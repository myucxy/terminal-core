/* SPDX-License-Identifier: GPL-3.0-only */
/* Link against an explicitly selected terminal-core library; no terminal/PTY/network is opened. */
#include "termlink_terminal.h"
#ifdef NDEBUG
#error This behavioral check requires assertions.
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>

static TlTerminalBuffer empty_buffer(void) {
    TlTerminalBuffer b = {0}; b.abi_version = TL_TERMINAL_ABI_VERSION; b.struct_size = sizeof(b); return b;
}
static void apply(TlTerminal *terminal, uint64_t sequence, const char *bytes) {
    TlTerminalEvent event = {0}; event.abi_version = TL_TERMINAL_ABI_VERSION; event.struct_size = sizeof(event);
    event.source_sequence = sequence; event.kind = TL_EVENT_OUTPUT;
    event.data = (const uint8_t *)bytes; event.data_len = strlen(bytes);
    assert(tl_terminal_apply_event(terminal, &event) == TL_STATUS_OK);
}
static TlTerminalCheckpoint *capture(TlTerminal *terminal) {
    TlTerminalCheckpoint *checkpoint = NULL;
    assert(tl_terminal_checkpoint_begin(terminal, &checkpoint) == TL_STATUS_OK); return checkpoint;
}
static void verify_cursor(TlTerminalCheckpoint *checkpoint, uint8_t blinking) {
    TlTerminalBuffer frame = empty_buffer();
    assert(tl_terminal_checkpoint_export_render_frame_v4(checkpoint, TL_RENDER_FRAME_V4_MAX_BYTES, &frame) == TL_STATUS_OK);
    assert(frame.len > 96 && memcmp(frame.data, "TLRFRM4\0", 8) == 0);
    assert(frame.data[68] == 1); /* underline shape, unchanged by mode 12 */
    assert(frame.data[69] == blinking);
    tl_terminal_buffer_free(&frame);
}
int main(void) {
    TlTerminalConfigV4 config = {0};
    config.abi_version = TL_TERMINAL_ABI_VERSION; config.struct_size = sizeof(config);
    config.columns = 32; config.rows = 2; config.initial_source_sequence = 63;
    config.output_profile = TL_OUTPUT_PROFILE_UTF8; config.width_profile = TL_WIDTH_PROFILE_LEGACY_V1;
    TlTerminal *terminal = NULL;
    assert(tl_terminal_create_v4(&config, &terminal) == TL_STATUS_OK);
    apply(terminal, 63, "\x1b[3 q\x1b[?12lAFTER-BLINK-OFF");
    TlTerminalCheckpoint *off = capture(terminal); verify_cursor(off, 0);
    TlTerminalBuffer snapshot = empty_buffer();
    assert(tl_terminal_checkpoint_export_snapshot(off, &snapshot) == TL_STATUS_OK);
    TlTerminal *restored = NULL;
    assert(tl_terminal_import_snapshot(snapshot.data, snapshot.len, &restored) == TL_STATUS_OK);
    TlTerminalCheckpoint *roundtrip = capture(restored); verify_cursor(roundtrip, 0);
    apply(restored, 64, "\x1b[?12hAFTER-BLINK-ON");
    TlTerminalCheckpoint *on = capture(restored); verify_cursor(on, 1);
    apply(restored, 65, "\r\nOUTPUT-CONTINUES");
    tl_terminal_buffer_free(&snapshot);
    tl_terminal_checkpoint_destroy(off); tl_terminal_checkpoint_destroy(roundtrip); tl_terminal_checkpoint_destroy(on);
    tl_terminal_destroy(restored); tl_terminal_destroy(terminal);
    puts("PASS C consumer: mode 12 off/on, unchanged cursor shape, V4 render, snapshot restore, continued output");
    return 0;
}
