//! Caller-owned scratch memory for using the C ABI from JavaScript.

use crate::{STATUS_INVALID_ARGUMENT, STATUS_OK};
use std::alloc::{Layout, alloc_zeroed, dealloc};
use std::cell::RefCell;
use std::collections::HashMap;
use std::ptr;

thread_local! {
    static ALLOCATIONS: RefCell<HashMap<*mut u8, Layout>> = RefCell::new(HashMap::new());
}

/// Allocates zero-filled scratch memory aligned for the wasm32 C ABI structs.
#[unsafe(no_mangle)]
pub extern "C" fn tl_terminal_wasm_alloc(byte_len: u32) -> *mut u8 {
    let Ok(layout) = Layout::from_size_align(byte_len as usize, 8) else {
        return ptr::null_mut();
    };
    if layout.size() == 0 {
        return ptr::null_mut();
    }

    ALLOCATIONS.with_borrow_mut(|allocations| {
        if allocations.try_reserve(1).is_err() {
            return ptr::null_mut();
        }
        // SAFETY: The validated layout has nonzero size.
        let data = unsafe { alloc_zeroed(layout) };
        if !data.is_null() {
            allocations.insert(data, layout);
        }
        data
    })
}

/// Releases live scratch memory. Null is accepted as a no-op.
#[unsafe(no_mangle)]
pub extern "C" fn tl_terminal_wasm_free(data: *mut u8) -> u32 {
    if data.is_null() {
        return STATUS_OK;
    }
    ALLOCATIONS.with_borrow_mut(|allocations| {
        let Some((base, layout)) = allocations.remove_entry(&data) else {
            return STATUS_INVALID_ARGUMENT;
        };
        // SAFETY: The registry yielded the original allocation and layout exactly once.
        unsafe { dealloc(base, layout) };
        STATUS_OK
    })
}
