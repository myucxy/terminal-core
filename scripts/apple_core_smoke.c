/* SPDX-License-Identifier: GPL-3.0-only */
/* Run against the packaged Apple framework, not a source/header search path. */
#include <TermLinkTerminalCore/termlink_terminal.h>
#ifdef NDEBUG
#error This smoke test requires assertions; compile without NDEBUG.
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>

static TlTerminalBuffer empty_buffer(void) {
    TlTerminalBuffer result = {0};
    result.abi_version = TL_TERMINAL_ABI_VERSION;
    result.struct_size = sizeof(result);
    return result;
}

static void exercise_profile(int graphics) {
    TlTerminalConfigV4 config = {0};
    config.abi_version = TL_TERMINAL_ABI_VERSION;
    config.struct_size = sizeof(config);
    config.columns = 80;
    config.rows = 24;
    config.initial_source_sequence = 1;
    config.history_capacity_rows = 128;
    config.output_profile = TL_OUTPUT_PROFILE_UTF8;
    config.width_profile = graphics ? TL_WIDTH_PROFILE_UNICODE_16 : TL_WIDTH_PROFILE_LEGACY_V1;
    TlTerminal *terminal = NULL;
    assert((graphics ? tl_terminal_create_graphics_v1(&config, &terminal)
                     : tl_terminal_create_v4(&config, &terminal)) == TL_STATUS_OK);
    assert(terminal != NULL);

    const uint8_t output[] = "\x1b[31mTermLink Apple\x1b[0m\r\n\xe4\xb8\xad\xe6\x96\x87";
    TlTerminalEvent event = {0};
    event.abi_version = TL_TERMINAL_ABI_VERSION;
    event.struct_size = sizeof(event);
    event.source_sequence = 1;
    event.kind = TL_EVENT_OUTPUT;
    event.data = output;
    event.data_len = sizeof(output) - 1;
    assert(tl_terminal_apply_event(terminal, &event) == TL_STATUS_OK);

    TlTerminalInputV1 input = {0};
    input.abi_version = TL_TERMINAL_ABI_VERSION;
    input.struct_size = sizeof(input);
    input.kind = TL_INPUT_KIND_KEY;
    input.key = TL_INPUT_KEY_CHARACTER;
    input.character = 'c';
    input.modifiers = TL_INPUT_MODIFIER_CONTROL;
    TlTerminalBuffer encoded = empty_buffer();
    assert(tl_terminal_encode_input_v1(terminal, &input, &encoded) == TL_STATUS_OK);
    assert(encoded.len == 1 && encoded.data[0] == 3);
    tl_terminal_buffer_free(&encoded);

    TlTerminalCheckpoint *checkpoint = NULL;
    assert(tl_terminal_checkpoint_begin(terminal, &checkpoint) == TL_STATUS_OK);
    TlTerminalCheckpointInfo info = {0};
    info.abi_version = TL_TERMINAL_ABI_VERSION;
    info.struct_size = sizeof(info);
    assert(tl_terminal_checkpoint_get_info(checkpoint, &info) == TL_STATUS_OK);
    assert(info.next_source_sequence == 2);
    TlTerminalBuffer frame = empty_buffer();
    assert((graphics ? tl_terminal_checkpoint_export_render_frame_v5(checkpoint, 0, &frame)
                     : tl_terminal_checkpoint_export_render_frame_v4(checkpoint, TL_RENDER_FRAME_V4_MAX_BYTES, &frame)) == TL_STATUS_OK);
    assert(frame.len > 8);
    assert(memcmp(frame.data, graphics ? "TLRFRM5\0" : "TLRFRM4\0", 8) == 0);
    TlTerminalBuffer snapshot = empty_buffer();
    assert((graphics ? tl_terminal_checkpoint_export_snapshot_graphics_v1(checkpoint, &snapshot)
                     : tl_terminal_checkpoint_export_snapshot(checkpoint, &snapshot)) == TL_STATUS_OK);
    TlTerminal *restored = NULL;
    assert((graphics ? tl_terminal_import_snapshot_graphics_v1(snapshot.data, snapshot.len, &restored)
                     : tl_terminal_import_snapshot(snapshot.data, snapshot.len, &restored)) == TL_STATUS_OK);
    assert(restored != NULL);
    printf("PASS %s: ABI/layout, VT/UTF-8, Ctrl+C, frame (%llu bytes), snapshot round-trip (%llu bytes)\n",
           graphics ? "graphics/Unicode16" : "legacy",
           (unsigned long long)frame.len, (unsigned long long)snapshot.len);
    tl_terminal_buffer_free(&frame);
    tl_terminal_buffer_free(&snapshot);
    tl_terminal_checkpoint_destroy(checkpoint);
    tl_terminal_destroy(restored);
    tl_terminal_destroy(terminal);
}

int main(void) {
    assert(tl_terminal_abi_version() == TL_TERMINAL_ABI_VERSION);
    assert(tl_terminal_config_v4_struct_size() == sizeof(TlTerminalConfigV4));
    assert(sizeof(TlTerminalConfigV4) == 112);
    assert(sizeof(TlTerminalEvent) == 56);
    assert(sizeof(TlTerminalBuffer) == 24);
    exercise_profile(0);
    exercise_profile(1);
    return 0;
}
