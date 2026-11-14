/* SPDX-License-Identifier: GPL-3.0-only */
#include "termlink_terminal.h"
#ifdef NDEBUG
#error This behavioral check requires assertions.
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>
static TlTerminalBuffer buffer(void) { TlTerminalBuffer b={0};b.abi_version=TL_TERMINAL_ABI_VERSION;b.struct_size=sizeof(b);return b; }
static TlTerminalEvent event(uint64_t seq,const char *s) { TlTerminalEvent e={0};e.abi_version=TL_TERMINAL_ABI_VERSION;e.struct_size=sizeof(e);e.source_sequence=seq;e.kind=TL_EVENT_OUTPUT;e.data=(const uint8_t *)s;e.data_len=strlen(s);return e; }
static void apply(TlTerminal *t,uint64_t seq,const char *s) { TlTerminalEvent e=event(seq,s);assert(tl_terminal_apply_event(t,&e)==TL_STATUS_OK); }
static void meta(TlTerminal *t) {
    for(unsigned i=0;i<2;i++) {
        TlTerminalInputV1 input={0};input.abi_version=TL_TERMINAL_ABI_VERSION;input.struct_size=sizeof(input);
        input.kind=TL_INPUT_KIND_KEY;input.key=TL_INPUT_KEY_CHARACTER;input.character='a';input.modifiers=i?TL_INPUT_MODIFIER_META:TL_INPUT_MODIFIER_ALT;
        TlTerminalBuffer b=buffer();assert(tl_terminal_encode_input_v1(t,&input,&b)==TL_STATUS_OK);
        assert(b.len==2&&memcmp(b.data,"\x1b" "a",2)==0);tl_terminal_buffer_free(&b);
    }
}
int main(void) {
    TlTerminalConfigV4 c={0};c.abi_version=TL_TERMINAL_ABI_VERSION;c.struct_size=sizeof(c);c.columns=32;c.rows=2;c.initial_source_sequence=63;c.output_profile=TL_OUTPUT_PROFILE_UTF8;c.width_profile=TL_WIDTH_PROFILE_LEGACY_V1;
    TlTerminal *t=NULL;assert(tl_terminal_create_v4(&c,&t)==TL_STATUS_OK);
    apply(t,63,"\x1b[?1034hSHELL-READY\r\n");meta(t);
    TlTerminalCheckpoint *cp=NULL;assert(tl_terminal_checkpoint_begin(t,&cp)==TL_STATUS_OK);
    TlTerminalBuffer snap=buffer();assert(tl_terminal_checkpoint_export_snapshot(cp,&snap)==TL_STATUS_OK);
    TlTerminal *restored=NULL;assert(tl_terminal_import_snapshot(snap.data,snap.len,&restored)==TL_STATUS_OK);meta(restored);
    apply(restored,64,"\x1b[?1034lCONTINUES");meta(restored);
    TlTerminalBuffer replies=buffer();TlTerminalEvent q=event(65,"\x1b[?1034$p");
    assert(tl_terminal_apply_event_with_host_effects_v2(restored,&q,&replies)==TL_STATUS_OK);
    const char expected[]="\x1b[?1034;4$y";int found=0;
    for(uint64_t i=0;i+sizeof(expected)-1<=replies.len;i++)if(memcmp(replies.data+i,expected,sizeof(expected)-1)==0)found=1;
    assert(found);tl_terminal_buffer_free(&replies);
    TlTerminalEvent unknown=event(66,"\x1b[?1034;9999h");assert(tl_terminal_apply_event(restored,&unknown)==TL_STATUS_UNSUPPORTED);
    tl_terminal_buffer_free(&snap);tl_terminal_checkpoint_destroy(cp);tl_terminal_destroy(restored);tl_terminal_destroy(t);
    puts("PASS fixed Meta 1034: recognized set/reset, UTF-8 ESC input, snapshot restore, DECRQM permanently reset, unknown mode rejection");
    return 0;
}
