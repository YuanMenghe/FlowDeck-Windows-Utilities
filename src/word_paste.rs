//! Paste images through the Word window that owns the original editor pane.
use super::*;
use std::sync::atomic::{AtomicBool, Ordering};
use windows::{
    core::{Interface, GUID, PCWSTR, VARIANT},
    Win32::{
        Foundation::HWND as ComHwnd,
        System::Com::{
            CoInitializeEx, CoUninitialize, IDispatch, COINIT_APARTMENTTHREADED, DISPATCH_FLAGS,
            DISPATCH_METHOD, DISPATCH_PROPERTYGET, DISPPARAMS,
        },
        UI::Accessibility::AccessibleObjectFromWindow,
    },
};

pub(crate) const FAILED: u32 = WM_APP + 83;
static BUSY: AtomicBool = AtomicBool::new(false);

pub(super) unsafe fn matches(target: HWND, pane: HWND) -> bool {
    unsafe fn has_class(hwnd: HWND, expected: &str) -> bool {
        let mut class = [0; 16];
        let len = GetClassNameW(hwnd, class.as_mut_ptr(), class.len() as i32);
        len > 0
            && class[..len as usize]
                .iter()
                .copied()
                .eq(expected.encode_utf16())
    }
    has_class(target, "OpusApp") && has_class(pane, "_WwG")
}

pub(super) fn start(popup: HWND, request: PendingShortcut) -> bool {
    if BUSY.swap(true, Ordering::AcqRel) {
        return false;
    }
    let (popup, target, pane, pid, sequence) = (
        popup as usize,
        request.target as usize,
        request.field as usize,
        request.pid,
        request.sequence,
    );
    if std::thread::Builder::new()
        .name("word-paste".into())
        .spawn(move || unsafe {
            let (popup, target, pane) = (popup as HWND, target as HWND, pane as HWND);
            let ready = || {
                GetClipboardSequenceNumber() == sequence
                    && GetClipboardOwner() == popup
                    && matches(target, pane)
                    && same_target(popup, target, pid)
                    && visible_target(target, pane)
                    && GetForegroundWindow() == target
                    && focus_of(target) == pane
            };
            let pasted = ready() && paste(pane, ready);
            BUSY.store(false, Ordering::Release);
            if !pasted {
                PostMessageW(popup, FAILED, sequence as usize, 0);
            }
        })
        .is_err()
    {
        BUSY.store(false, Ordering::Release);
        return false;
    }
    true
}

unsafe fn paste(pane: HWND, ready: impl FnOnce() -> bool) -> bool {
    if CoInitializeEx(None, COINIT_APARTMENTTHREADED).is_err() {
        return false;
    }
    let result = paste_selection(pane, ready);
    CoUninitialize();
    result
}

unsafe fn paste_selection(pane: HWND, ready: impl FnOnce() -> bool) -> bool {
    const OBJID_NATIVEOM: u32 = 0xfffffff0;
    const VT_DISPATCH: u16 = 9;
    let mut raw = null_mut();
    if AccessibleObjectFromWindow(ComHwnd(pane), OBJID_NATIVEOM, &IDispatch::IID, &mut raw).is_err()
        || raw.is_null()
    {
        return false;
    }
    let document_window = IDispatch::from_raw(raw);
    let mut selected = VARIANT::default();
    if invoke(
        &document_window,
        windows::core::w!("Selection"),
        DISPATCH_PROPERTYGET,
        Some(&mut selected),
        || true,
    )
    .is_err()
    {
        return false;
    }
    let value = selected.as_raw().Anonymous.Anonymous;
    if value.vt != VT_DISPATCH || value.Anonymous.pdispVal.is_null() {
        return false;
    }
    let dispatch = value.Anonymous.pdispVal;
    let Some(selection) = IDispatch::from_raw_borrowed(&dispatch) else {
        return false;
    };
    // Do not retry after invoking Paste. An error can arrive after Word edits.
    invoke(
        selection,
        windows::core::w!("Paste"),
        DISPATCH_METHOD,
        None,
        ready,
    )
    .is_ok()
}

unsafe fn invoke(
    object: &IDispatch,
    name: PCWSTR,
    flags: DISPATCH_FLAGS,
    result: Option<*mut VARIANT>,
    ready: impl FnOnce() -> bool,
) -> windows::core::Result<()> {
    let mut member = 0;
    object.GetIDsOfNames(&GUID::zeroed(), &name, 1, 0, &mut member)?;
    if !ready() {
        return Err(windows::core::Error::from_hresult(
            windows::Win32::Foundation::E_ABORT,
        ));
    }
    object.Invoke(
        member,
        &GUID::zeroed(),
        0,
        flags,
        &DISPPARAMS::default(),
        result,
        None,
        None,
    )
}
