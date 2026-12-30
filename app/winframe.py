"""app/winframe.py —— 桌面壳的无标题栏窗口(Windows,ctypes 实现)。

桌面壳的顶栏由页面自绘(见 static/titlebar.js),窗口不能再靠系统标题栏,但也不能丢掉
系统的窗口行为:拖边缘改大小、Aero 贴靠、Win+方向键、最大化铺满工作区、双击还原。

做法参考 pywebview master 的无边框实现(BSD-3-Clause;r0x0r/pywebview
webview/platforms/win32.py,commit 3b56067,对应上游 PR #1893、#1927):
  1. 只去掉 WS_CAPTION,保留 WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX,
     左右下三边的缩放与系统窗口命令仍由 Windows 按这组样式处理;
  2. 挂窗口子类过程(SetWindowSubclass):
     - WM_NCCALCSIZE 把原本属于标题栏的那一条还给客户区(最大化时保留系统内缩);
     - WM_GETMINMAXINFO 按工作区限制最大化尺寸 —— 没有标题栏的窗口默认会盖住任务栏;
  3. 顶边缩放:顶边的非客户区让给客户区后,鼠标落在 WebView2 上,系统收不到命中测试,
     所以在顶边叠一个不可见的子窗口,由它返回 HTTOP 并发起 SC_SIZE。

为什么不用 pywebview 6.2.1 的 frameless=True:它把 FormBorderStyle 设成 None,连
WS_THICKFRAME 一起丢了 —— 拖边缘、贴靠、双击最大化全部消失;上游在 6.2.1 之后才改成
保留原生缩放边框,尚未发版。

非 Windows 或句柄无效时所有函数安全返回 False,不抛异常。
"""

from __future__ import annotations

import ctypes
import sys


def _clamp_rect_to_work(rect: dict, work: tuple[int, int, int, int]) -> dict:
    """把常规窗口矩形夹进显示器工作区;尺寸大于工作区时先收尺寸再定位。

    纯函数,不读写系统状态:记录窗口位置时不调用它,只在启动恢复后调用一次,
    这样多屏/缩放变化后窗口能回到可见范围,又不会把原本合法的坐标永久改写。
    """
    left, top, right, bottom = work
    max_w = max(0, right - left)
    max_h = max(0, bottom - top)
    w = min(max(0, int(rect["w"])), max_w)
    h = min(max(0, int(rect["h"])), max_h)
    x = max(left, min(int(rect["x"]), right - w))
    y = max(top, min(int(rect["y"]), bottom - h))
    return {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}


if sys.platform == "win32":
    from ctypes import wintypes

    _GWL_STYLE = -16
    _WS_CAPTION = 0x00C00000
    _WS_SYSMENU = 0x00080000
    _WS_THICKFRAME = 0x00040000
    _WS_MINIMIZEBOX = 0x00020000
    _WS_MAXIMIZEBOX = 0x00010000
    _WS_CHILD = 0x40000000
    _WS_EX_LAYERED = 0x00080000
    _WS_EX_NOREDIRECTIONBITMAP = 0x00200000
    _LWA_ALPHA = 0x2

    _WM_NCCALCSIZE = 0x0083
    _WM_NCHITTEST = 0x0084
    _WM_SETCURSOR = 0x0020
    _WM_SYSCOMMAND = 0x0112
    _WM_GETMINMAXINFO = 0x0024
    _WM_NCDESTROY = 0x0082
    _WM_SIZE = 0x0005
    _WM_NCLBUTTONDOWN = 0x00A1
    _SC_SIZE = 0xF000
    _HT_CAPTION = 0x0002
    _VK_LBUTTON = 0x01

    _HTLEFT = 10
    _HTRIGHT = 11
    _HTTOP = 12
    _HTTOPLEFT = 13
    _HTTOPRIGHT = 14
    _HTBOTTOM = 15
    _HTBOTTOMLEFT = 16
    _HTBOTTOMRIGHT = 17
    # 缩放边框的鼠标指针:IDC_SIZEWE / IDC_SIZENS / IDC_SIZENESW / IDC_SIZENWSE
    _RESIZE_CURSORS = {
        _HTLEFT: 32644,
        _HTRIGHT: 32644,
        _HTTOP: 32645,
        _HTTOPLEFT: 32642,
        _HTTOPRIGHT: 32643,
        _HTBOTTOM: 32645,
        _HTBOTTOMLEFT: 32643,
        _HTBOTTOMRIGHT: 32642,
    }

    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOZORDER = 0x0004
    _SWP_NOACTIVATE = 0x0010
    _SWP_FRAMECHANGED = 0x0020
    _SWP_SHOWWINDOW = 0x0040
    _SW_HIDE = 0

    _DWMWA_BORDER_COLOR = 34
    _DWMWA_COLOR_NONE = 0xFFFFFFFE

    _TOP_BORDER_CLASS = "casebook_top_resize_border"
    _FRAMELESS_SUBCLASS_ID = 0x7077

    _user32 = ctypes.windll.user32
    _comctl32 = ctypes.windll.comctl32
    _kernel32 = ctypes.windll.kernel32
    _dwmapi = ctypes.windll.dwmapi

    _SubclassProcType = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        ctypes.c_size_t,
        ctypes.c_size_t,
    )
    _WndProcType = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WndProcType),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    class _MINMAXINFO(ctypes.Structure):
        _fields_ = [
            ("ptReserved", wintypes.POINT),
            ("ptMaxSize", wintypes.POINT),
            ("ptMaxPosition", wintypes.POINT),
            ("ptMinTrackSize", wintypes.POINT),
            ("ptMaxTrackSize", wintypes.POINT),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    class _WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.UINT),
            ("flags", wintypes.UINT),
            ("showCmd", wintypes.UINT),
            ("ptMinPosition", wintypes.POINT),
            ("ptMaxPosition", wintypes.POINT),
            ("rcNormalPosition", wintypes.RECT),
        ]

    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowLongW.restype = ctypes.c_long
    _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.GetWindowPlacement.restype = wintypes.BOOL
    _user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
    _user32.SetWindowPlacement.restype = wintypes.BOOL
    _user32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromRect.restype = wintypes.HANDLE
    _user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetClientRect.restype = wintypes.BOOL
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetDpiForWindow.restype = wintypes.UINT
    _user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    try:
        _shcore = ctypes.windll.shcore
        _shcore.GetDpiForMonitor.restype = ctypes.c_long
        _shcore.GetDpiForMonitor.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.UINT),
        ]
    except (AttributeError, OSError):
        _shcore = None
    _user32.AdjustWindowRectExForDpi.restype = wintypes.BOOL
    _user32.AdjustWindowRectExForDpi.argtypes = [
        ctypes.POINTER(wintypes.RECT),
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
        wintypes.UINT,
    ]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.ReleaseCapture.restype = wintypes.BOOL
    _user32.ReleaseCapture.argtypes = []
    _user32.LoadCursorW.restype = wintypes.HANDLE
    _user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.SetCursor.restype = wintypes.HANDLE
    _user32.SetCursor.argtypes = [wintypes.HANDLE]
    _user32.RegisterClassW.restype = wintypes.ATOM
    _user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.FindWindowExW.restype = wintypes.HWND
    _user32.FindWindowExW.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
    ]
    _user32.GetParent.restype = wintypes.HWND
    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    _user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        wintypes.COLORREF,
        wintypes.BYTE,
        wintypes.DWORD,
    ]
    _user32.MonitorFromWindow.restype = wintypes.HANDLE
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]

    _comctl32.SetWindowSubclass.restype = wintypes.BOOL
    _comctl32.SetWindowSubclass.argtypes = [
        wintypes.HWND,
        _SubclassProcType,
        ctypes.c_size_t,
        ctypes.c_size_t,
    ]
    _comctl32.RemoveWindowSubclass.restype = wintypes.BOOL
    _comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, _SubclassProcType, ctypes.c_size_t]
    _comctl32.DefSubclassProc.restype = ctypes.c_ssize_t
    _comctl32.DefSubclassProc.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]

    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

    _dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]

    def _resize_border_width(hwnd: int) -> int:
        """Windows 给带 WS_THICKFRAME 的窗口留的缩放边框宽度(随 DPI 变化)。"""
        rect = wintypes.RECT()
        _user32.AdjustWindowRectExForDpi(
            ctypes.byref(rect), _WS_THICKFRAME, False, 0, _user32.GetDpiForWindow(hwnd)
        )
        return -rect.left

    def _resize_border_hit_test(hwnd: int, lparam: int) -> int | None:
        """按窗口内沿的边框宽度判定命中哪条缩放边。"""
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        rect = wintypes.RECT()
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
        border = _resize_border_width(hwnd)
        left = x < rect.left + border
        right = x >= rect.right - border

        if y < rect.top + border:
            return _HTTOPLEFT if left else _HTTOPRIGHT if right else _HTTOP
        if y >= rect.bottom - border:
            return _HTBOTTOMLEFT if left else _HTBOTTOMRIGHT if right else _HTBOTTOM
        if left:
            return _HTLEFT
        if right:
            return _HTRIGHT
        return None

    def _top_border_window_proc(hwnd, msg, wparam, lparam):
        if msg == _WM_NCHITTEST:
            return _resize_border_hit_test(hwnd, lparam) or _HTTOP

        if msg == _WM_SETCURSOR:
            cursor = _RESIZE_CURSORS.get(lparam & 0xFFFF)
            if cursor is not None:
                _user32.SetCursor(_user32.LoadCursorW(None, cursor))
                return 1

        if msg == _WM_NCLBUTTONDOWN and wparam in _RESIZE_CURSORS:
            # SC_SIZE 低四位选边:WMSZ_TOP (3) 到 WMSZ_TOPRIGHT (5)
            _user32.SendMessageW(
                _user32.GetParent(hwnd), _WM_SYSCOMMAND, _SC_SIZE | (wparam - 9), lparam
            )
            return 0

        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # 注册后常驻:Windows 在窗口销毁前都会回调它,不能被 GC 回收
    _top_border_proc = _WndProcType(_top_border_window_proc)
    _top_border_class_registered = False

    def _create_top_border(hwnd: int) -> None:
        """在顶边缩放区叠一个不可见子窗口:WebView2 盖住了客户区,鼠标要由它接。"""
        global _top_border_class_registered

        if _user32.FindWindowExW(hwnd, None, _TOP_BORDER_CLASS, None):
            return

        instance = _kernel32.GetModuleHandleW(None)
        if not _top_border_class_registered:
            window_class = _WNDCLASSW(
                lpfnWndProc=_top_border_proc,
                hInstance=instance,
                lpszClassName=_TOP_BORDER_CLASS,
            )
            _top_border_class_registered = bool(_user32.RegisterClassW(ctypes.byref(window_class)))

        # 分层且不建重定向位图 → 什么都不画,网页透出来;不设分层属性收不到鼠标
        child = _user32.CreateWindowExW(
            _WS_EX_LAYERED | _WS_EX_NOREDIRECTIONBITMAP,
            _TOP_BORDER_CLASS,
            None,
            _WS_CHILD,
            0,
            0,
            0,
            0,
            hwnd,
            None,
            instance,
            None,
        )
        if child:
            _user32.SetLayeredWindowAttributes(child, 0, 255, _LWA_ALPHA)

    def _update_top_border(hwnd: int) -> None:
        """顶边缩放条贴合窗口宽度;最大化(或不再可缩放)时隐藏。"""
        child = _user32.FindWindowExW(hwnd, None, _TOP_BORDER_CLASS, None)
        if not child:
            return

        resizable = _user32.GetWindowLongW(hwnd, _GWL_STYLE) & _WS_THICKFRAME
        if not resizable or _user32.IsZoomed(hwnd):
            _user32.ShowWindow(child, _SW_HIDE)
            return

        client = wintypes.RECT()
        _user32.GetClientRect(hwnd, ctypes.byref(client))
        _user32.SetWindowPos(
            child,
            None,  # HWND_TOP
            0,
            0,
            client.right,
            _resize_border_width(hwnd),
            _SWP_NOACTIVATE | _SWP_SHOWWINDOW,
        )

    def _frameless_window_proc(hwnd, msg, wparam, lparam, subclass_id, ref_data):
        if msg == _WM_NCCALCSIZE and wparam:
            # 没标题栏时 Windows 会把顶边缩放边框画成窗口里的一条白带,这里把它还给客户区;
            # 最大化时窗口本来就要超出显示器一个边框宽度,保持系统算好的内缩
            params = _NCCALCSIZE_PARAMS.from_address(lparam)
            top = params.rgrc[0].top
            result = _comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)
            if _user32.IsZoomed(hwnd):
                return result
            params.rgrc[0].top = top
            return result

        if msg == _WM_SIZE:
            result = _comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)
            _update_top_border(hwnd)
            return result

        if msg == _WM_GETMINMAXINFO and _user32.GetWindowLongW(hwnd, _GWL_STYLE) & _WS_THICKFRAME:
            # 没有标题栏后,系统默认把窗口最大化到整个显示器(会盖住任务栏),这里限回工作区
            result = _comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            monitor = _user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                mmi = _MINMAXINFO.from_address(lparam)
                border_x, border_y = -mmi.ptMaxPosition.x, -mmi.ptMaxPosition.y
                work, bounds = info.rcWork, info.rcMonitor
                mmi.ptMaxPosition.x = work.left - bounds.left - border_x
                mmi.ptMaxPosition.y = work.top - bounds.top - border_y
                mmi.ptMaxSize.x = work.right - work.left + 2 * border_x
                mmi.ptMaxSize.y = work.bottom - work.top + 2 * border_y
            return result

        if msg == _WM_NCDESTROY:
            _comctl32.RemoveWindowSubclass(hwnd, _frameless_subclass_proc, subclass_id)

        return _comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)

    # 所有窗口共用,常驻(生命周期同 _top_border_proc)
    _frameless_subclass_proc = _SubclassProcType(_frameless_window_proc)

    def remove_caption(hwnd: int) -> bool:
        """去掉系统标题栏,保留原生缩放边框与窗口命令;成功返回 True。

        只在普通(可缩放)窗口上调用一次;重复调用会覆盖同一个子类 id,是无害的。
        """
        if not hwnd:
            return False
        style = _user32.GetWindowLongW(hwnd, _GWL_STYLE)
        keep = _WS_SYSMENU | _WS_MINIMIZEBOX | _WS_MAXIMIZEBOX | _WS_THICKFRAME
        new_style = (style & ~_WS_CAPTION) | keep

        subclassed = _comctl32.SetWindowSubclass(
            hwnd, _frameless_subclass_proc, _FRAMELESS_SUBCLASS_ID, 0
        )
        if new_style != style or subclassed:
            _user32.SetWindowLongW(hwnd, _GWL_STYLE, new_style)
            _user32.SetWindowPos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                _SWP_FRAMECHANGED | _SWP_NOACTIVATE | _SWP_NOZORDER | _SWP_NOMOVE | _SWP_NOSIZE,
            )

        if subclassed:
            _create_top_border(hwnd)
            _update_top_border(hwnd)

        # Windows 11:隐藏窗口外沿那条 1px 描边;旧系统上属性不支持,忽略返回值
        _dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_BORDER_COLOR,
            ctypes.byref(ctypes.c_int(_DWMWA_COLOR_NONE)),
            ctypes.sizeof(ctypes.c_int),
        )
        return bool(subclassed)

    def is_zoomed(hwnd: int) -> bool:
        """窗口当前是否最大化(系统状态,不信 JS 自己记的)。"""
        return bool(hwnd) and bool(_user32.IsZoomed(hwnd))

    def start_drag(hwnd: int) -> bool:
        """由网页顶栏按下触发:把左键按下的这次拖动交给系统移动循环(HTCAPTION)。

        贴靠、拖到屏幕顶端最大化、从最大化拖下来还原都由系统按窗口样式处理。
        用 GetAsyncKeyState 而不是 GetKeyState:本函数跑在桥接线程,后者只反映该线程
        自己的输入队列。
        """
        if not hwnd or not (_user32.GetAsyncKeyState(_VK_LBUTTON) & 0x8000):
            return False
        _user32.ReleaseCapture()
        _user32.SendMessageW(hwnd, _WM_NCLBUTTONDOWN, _HT_CAPTION, 0)
        return True

    def _monitor_for_rect(rect: dict):
        """矩形最近的显示器(用常规矩形取,不跟着最大化窗口外框跑)。"""
        box = wintypes.RECT(
            int(rect["x"]),
            int(rect["y"]),
            int(rect["x"]) + int(rect["w"]),
            int(rect["y"]) + int(rect["h"]),
        )
        return _user32.MonitorFromRect(ctypes.byref(box), 2)  # MONITOR_DEFAULTTONEAREST

    def _monitor_work_area(monitor) -> tuple[int, int, int, int] | None:
        if not monitor:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        work = info.rcWork
        return (int(work.left), int(work.top), int(work.right), int(work.bottom))

    def window_placement(hwnd: int) -> dict | None:
        """窗口的常规(还原后)位置与最大化状态(原始物理像素,不做夹取)。

        最大化时窗口外框是整块屏幕,不能拿它当下次的还原尺寸;
        GetWindowPlacement 的 rcNormalPosition 记的正是还原后的位置。
        这里不按当前显示器裁切:窗口在副屏最大化时,当前工作区并不是它恢复后的归属,
        每次保存都裁会把多屏布局永久改写。可见性只在启动恢复时用 ensure_visible() 兜底。
        """
        if not hwnd:
            return None
        placement = _WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if not _user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
            return None
        rect = placement.rcNormalPosition
        return {
            "x": int(rect.left),
            "y": int(rect.top),
            "w": int(rect.right - rect.left),
            "h": int(rect.bottom - rect.top),
            "maximized": bool(_user32.IsZoomed(hwnd)),
        }

    def ensure_visible(hwnd: int) -> bool:
        """启动恢复后把落在屏幕外/超出工作区的常规窗口夹回可见范围。

        在 GUI 线程调用。只调整 rcNormalPosition,不改最大化状态。
        """
        if not hwnd:
            return False
        placement = _WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if not _user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
            return False
        rect = placement.rcNormalPosition
        current = {
            "x": int(rect.left),
            "y": int(rect.top),
            "w": int(rect.right - rect.left),
            "h": int(rect.bottom - rect.top),
        }
        work = _monitor_work_area(_monitor_for_rect(current))
        if work is None:
            return False
        clamped = _clamp_rect_to_work(current, work)
        if clamped == current:
            return False
        placement.rcNormalPosition = wintypes.RECT(
            clamped["x"],
            clamped["y"],
            clamped["x"] + clamped["w"],
            clamped["y"] + clamped["h"],
        )
        return bool(_user32.SetWindowPlacement(hwnd, ctypes.byref(placement)))

    def dpi_scale(hwnd: int, rect: dict | None = None) -> float:
        """窗口几何所属显示器的缩放系数(96 DPI = 1.0)。

        pywebview 的窗口几何接口与 window.json 都以逻辑像素记账,
        GetWindowPlacement 给的是物理像素;跨接口时必须按这个系数换算。
        传 rect(通常是 rcNormalPosition)时按它最近的显示器取 DPI:
        窗口在副屏最大化时,GetDpiForWindow 看到的是当前屏而非恢复后的屏。
        """
        if rect is not None and _shcore is not None:
            monitor = _monitor_for_rect(rect)
            if monitor:
                dpi_x = wintypes.UINT()
                dpi_y = wintypes.UINT()
                try:
                    hr = _shcore.GetDpiForMonitor(
                        monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
                    )
                except OSError:
                    hr = -1
                if hr == 0 and dpi_x.value > 0:
                    return dpi_x.value / 96.0
        if not hwnd:
            return 1.0
        dpi = int(_user32.GetDpiForWindow(hwnd) or 0)
        return dpi / 96.0 if dpi > 0 else 1.0

else:

    def remove_caption(hwnd: int) -> bool:
        return False

    def is_zoomed(hwnd: int) -> bool:
        return False

    def start_drag(hwnd: int) -> bool:
        return False

    def window_placement(hwnd: int) -> dict | None:
        return None

    def ensure_visible(hwnd: int) -> bool:
        return False

    def dpi_scale(hwnd: int, rect: dict | None = None) -> float:
        return 1.0
