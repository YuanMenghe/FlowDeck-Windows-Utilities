use super::*;
#[test]
fn local_text_in_half_size_pin() {
    if std::env::var_os("FLOWDECK_TEST_OCR_SAMPLE").is_none() {
        return;
    }
    unsafe {
        let mut info: BITMAPINFO = zeroed();
        info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as _;
        info.bmiHeader.biWidth = 640;
        info.bmiHeader.biHeight = -240;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        let dc = CreateCompatibleDC(null_mut());
        let mut ptr = null_mut();
        let bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
        assert!(!ptr.is_null());
        let old = SelectObject(dc, bitmap);
        PatBlt(dc, 0, 0, 640, 240, WHITENESS);
        let font = CreateFontW(-60, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, w!("Arial"));
        let prev = SelectObject(dc, font);
        TextOutW(dc, 40, 30, w!("SAMPLE 2026"), 11);
        TextOutW(dc, 40, 150, w!("HIDDEN 5678"), 11);
        GdiFlush();
        let data = std::slice::from_raw_parts(ptr.cast::<u8>(), 640 * 240 * 4).to_vec();
        SelectObject(dc, prev);
        SelectObject(dc, old);
        DeleteObject(font);
        DeleteObject(bitmap);
        DeleteDC(dc);
        assert!(display(640, 240, data, -28000, -28000, 0.5, 160, false));
        let h = PINS.with_borrow(|m| *m.keys().next().unwrap());
        SendMessageW(h, WM_KEYDOWN, 79, 0);
        SendMessageW(h, WM_LBUTTONDOWN, 0, 0);
        SendMessageW(h, WM_LBUTTONUP, 0, 320 | (60 << 16));
        let (w, height, data, destination) = SAMPLE.take().unwrap();
        assert_eq!(destination, Destination::Review);
        assert_eq!((w, height), (640, 120));
        let png = crate::export::png(w, height, &data).unwrap();
        let result = crate::ocr::recognize(png, false).unwrap();
        assert!(
            result.contains("2026") && !result.contains("5678"),
            "{result}"
        );
        SendMessageW(h, WM_MOUSEMOVE, 0, 10 | (10 << 16));
        let pin = PINS.with_borrow(|m| m[&h].clone());
        let (action, r) = badges(h, &pin).next().unwrap();
        assert_eq!(action, Quick::CopyText);
        let click = (r.left + 1) as isize | (((r.top + 1) as isize) << 16);
        SendMessageW(h, WM_LBUTTONDOWN, 0, click);
        SendMessageW(h, WM_LBUTTONUP, 0, click);
        let (w, height, data, destination) = SAMPLE.take().unwrap();
        assert_eq!(destination, Destination::Clipboard);
        DestroyWindow(h);
        assert_eq!((w, height), (640, 240));
        let result =
            crate::ocr::recognize(crate::export::png(w, height, &data).unwrap(), false).unwrap();
        assert!(
            result.contains("2026") && result.contains("5678"),
            "{result}"
        );
    }
}
