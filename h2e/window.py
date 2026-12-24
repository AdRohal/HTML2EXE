"""The builder's own window: no standard title bar, but it behaves like any other Windows program.

pywebview's frameless window has no real frame: maximizing covers the taskbar, there is nothing to resize it with, and Windows
does not snap it to the screen edges. Here the real frame is given back and only its drawing is left out, so Windows itself
does the moving, resizing, snapping and maximizing. The page says where a drag starts (see "window controls" in app.js).
"""
import ctypes
import sys
from ctypes import wintypes

WM_NCCALCSIZE, WM_NCACTIVATE, WM_NCDESTROY, WM_NCLBUTTONDOWN = 0x83, 0x86, 0x82, 0xA1
GWL_STYLE, FRAME = -16, 0x00C00000 | 0x00080000 | 0x00040000 | 0x00020000 | 0x00010000   # caption, menu, sizing border, min, max
NOSIZE, NOMOVE, NOZORDER, NOACTIVATE, FRAMECHANGED = 1, 2, 4, 0x10, 0x20
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
# the part of a window frame a drag takes hold of (HT* values of Windows)
PARTS = {'title': 2, 'left': 10, 'right': 11, 'top': 12, 'top-left': 13, 'top-right': 14, 'bottom': 15, 'bottom-left': 16, 'bottom-right': 17}


class MONITORINFO(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT), ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


class APPBARDATA(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('hwnd', wintypes.HWND), ('message', wintypes.UINT), ('edge', wintypes.UINT),
                ('rect', wintypes.RECT), ('param', wintypes.LPARAM)]


def usable_area(monitor, work, hidden_bars=()):
    """Where a maximized window belongs: ``(left, top, right, bottom)`` without the taskbar.

    ``hidden_bars``: screen edges (0 left, 1 top, 2 right, 3 bottom) with a taskbar that hides itself. Two pixels stay free there,
    otherwise it could not be called up with the mouse any more.
    """
    area = list(work)
    for edge in hidden_bars:
        if area[edge] == monitor[edge]:
            area[edge] += 2 if edge < 2 else -2
    return tuple(area)


class NativeFrame:
    """Gives one frameless window its Windows behaviour back. Create it on the thread that owns the window."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.user32, self.shell32, self.comctl32 = (ctypes.WinDLL(n) for n in ('user32', 'shell32', 'comctl32'))
        u, void = self.user32, ctypes.c_void_p
        u.GetWindowLongPtrW.restype = u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [void, ctypes.c_int]
        u.SetWindowLongPtrW.argtypes = [void, ctypes.c_int, ctypes.c_ssize_t]
        u.SetWindowPos.argtypes = [void, void] + [ctypes.c_int] * 4 + [wintypes.UINT]
        u.MonitorFromRect.argtypes, u.MonitorFromRect.restype = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD], void
        u.GetMonitorInfoW.argtypes = [void, ctypes.POINTER(MONITORINFO)]
        u.PostMessageW.argtypes = [void, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetAsyncKeyState.restype = ctypes.c_short
        for name in ('IsZoomed', 'ReleaseCapture', 'ShowWindowAsync'):
            getattr(u, name).argtypes = {'IsZoomed': [void], 'ReleaseCapture': [], 'ShowWindowAsync': [void, ctypes.c_int]}[name]
        self.shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
        self.shell32.SHAppBarMessage.restype = ctypes.c_size_t
        args = [void, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, *args, ctypes.c_size_t, ctypes.c_size_t)
        self.comctl32.DefSubclassProc.argtypes, self.comctl32.DefSubclassProc.restype = args, ctypes.c_ssize_t
        self.comctl32.SetWindowSubclass.argtypes = [void, proc_type, ctypes.c_size_t, ctypes.c_size_t]
        self.comctl32.RemoveWindowSubclass.argtypes = [void, proc_type, ctypes.c_size_t]
        self._proc = proc_type(self._message)                    # kept: Windows calls it for as long as the window lives
        if not self.comctl32.SetWindowSubclass(hwnd, self._proc, 1, 0):
            raise OSError('The window frame could not be set up.')
        u.SetWindowLongPtrW(hwnd, GWL_STYLE, u.GetWindowLongPtrW(hwnd, GWL_STYLE) | FRAME)
        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED)

    # ------------------------------------------------------------------------------------------ called by Windows
    def _message(self, hwnd, message, wparam, lparam, _id, _data):
        default = self.comctl32.DefSubclassProc
        if message == WM_NCCALCSIZE and wparam:
            if self.maximized():                                 # Windows lets a maximized window stick out on all sides
                page = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT)).contents
                page.left, page.top, page.right, page.bottom = self._area(page)
            return 0                                             # the page fills the whole window: no visible frame
        if message == WM_NCACTIVATE:
            return default(hwnd, message, wparam, -1)            # -1: do not paint the standard title bar
        if message == WM_NCDESTROY:
            self.comctl32.RemoveWindowSubclass(hwnd, self._proc, 1)
        return default(hwnd, message, wparam, lparam)

    def _area(self, rect):
        """The part of the monitor under ``rect`` that a maximized window may use."""
        info = MONITORINFO(size=ctypes.sizeof(MONITORINFO))
        self.user32.GetMonitorInfoW(self.user32.MonitorFromRect(ctypes.byref(rect), 2), ctypes.byref(info))
        monitor, work = ((r.left, r.top, r.right, r.bottom) for r in (info.monitor, info.work))
        hidden = []
        for edge in range(4):                                    # 0x0B: the taskbar that hides itself on this edge of this monitor
            data = APPBARDATA(size=ctypes.sizeof(APPBARDATA), edge=edge, rect=info.monitor)
            if self.shell32.SHAppBarMessage(0x0B, ctypes.byref(data)):
                hidden.append(edge)
        return usable_area(monitor, work, hidden)

    # ------------------------------------------------------------------------------------------ called by the page
    def maximized(self):
        return bool(self.user32.IsZoomed(self.hwnd))

    def toggle_maximize(self):
        self.user32.ShowWindowAsync(self.hwnd, SW_RESTORE if self.maximized() else SW_MAXIMIZE)

    def minimize(self):
        self.user32.ShowWindowAsync(self.hwnd, SW_MINIMIZE)

    def drag(self, part):
        """Hand a drag that began in the page over to Windows. Runs on the window's thread."""
        button = 2 if self.user32.GetSystemMetrics(23) else 1    # left-handed mouse: the buttons are swapped
        if self.user32.GetAsyncKeyState(button) >= 0:
            return                                               # already let go: the window would stick to the mouse
        self.user32.ReleaseCapture()
        point = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        self.user32.PostMessageW(self.hwnd, WM_NCLBUTTONDOWN, PARTS[part], (point.y & 0xFFFF) << 16 | point.x & 0xFFFF)


class Controls:
    """What the title bar of the page can ask for. Falls back to pywebview when the native frame is not there."""

    def __init__(self, window):
        self.window, self.frame = window, None
        window.events.shown += self._attach

    def _on_window_thread(self, action):
        from System import Action
        self.window.native.BeginInvoke(Action(action))

    def _attach(self):
        if sys.platform != 'win32':
            return

        def attach():
            try:
                self.frame = NativeFrame(self.window.native.Handle.ToInt64())
            except Exception as exc:  # noqa: BLE001 - the window still works, only simpler
                print(f'Window frame: {exc}')
        try:
            self._on_window_thread(attach)
        except Exception as exc:  # noqa: BLE001
            print(f'Window frame: {exc}')

    def minimize(self):
        self.frame.minimize() if self.frame else self.window.minimize()

    def toggle_maximize(self):
        self.frame.toggle_maximize() if self.frame else self.window.toggle_fullscreen()

    def drag(self, part):
        if part not in PARTS:
            raise ValueError('Unknown part of the window.')
        if self.frame:
            self._on_window_thread(lambda: self.frame.drag(part))
