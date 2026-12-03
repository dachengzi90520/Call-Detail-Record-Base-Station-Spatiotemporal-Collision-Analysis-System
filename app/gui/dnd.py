"""Windows 原生拖拽：ctypes 调用 DragAcceptFiles + 子类化窗口过程处理 WM_DROPFILES。

Tkinter 没有拖拽 API，且本项目不允许引入第三方 GUI 库，因此直接走 Win32。
拖拽失败（权限、UIPI、非 Windows）只影响拖拽路径，按钮选取始终可用。
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
DRAG_ACCEPT_EXTS = (".xlsx", ".xlsm")

DND_AVAILABLE = False
LAST_ERROR = ""

if sys.platform.startswith("win"):
    try:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        _set_long = getattr(_user32, "SetWindowLongPtrW", None) or _user32.SetWindowLongW
        _set_long.restype = ctypes.c_void_p
        _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]

        _user32.CallWindowProcW.restype = ctypes.c_ssize_t
        _user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM]

        _shell32.DragAcceptFiles.restype = None
        _shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        _shell32.DragFinish.restype = None
        _shell32.DragFinish.argtypes = [wintypes.HANDLE]
        _shell32.DragQueryFileW.restype = wintypes.UINT
        _shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)
        DND_AVAILABLE = True
    except Exception as exc:  # pragma: no cover - 非 Windows 或受限环境
        LAST_ERROR = "%s: %s" % (type(exc).__name__, exc)
else:
    WNDPROC = None
    LAST_ERROR = "当前系统不是 Windows，拖拽功能不可用"


def is_supported_file(path: str) -> bool:
    """只收 .xlsx/.xlsm，并忽略 Excel 打开时生成的 ~$ 锁文件。"""
    name = os.path.basename(str(path))
    if name.startswith("~$"):
        return False
    return os.path.splitext(name)[1].lower() in DRAG_ACCEPT_EXTS


def filter_paths(raw_paths) -> list:
    seen = set()
    result = []
    for item in raw_paths:
        path = os.path.abspath(str(item).strip())
        if not path or path in seen:
            continue
        if not is_supported_file(path):
            continue
        seen.add(path)
        result.append(path)
    return result


def _candidate_hwnds(widget) -> list:
    """Tk 顶层窗口与客户区子窗口都可能是投放目标，两个都挂上最稳妥。"""
    hwnds = []
    try:
        widget.update_idletasks()
    except Exception:
        pass
    try:
        raw = widget.wm_frame()
        if raw:
            hwnds.append(int(str(raw), 16))
    except Exception:
        pass
    try:
        child = int(widget.winfo_id())
        try:
            parent = int(_user32.GetParent(wintypes.HWND(child)) or 0)
            if parent and parent not in hwnds:
                hwnds.append(parent)
        except Exception:
            pass
        if child and child not in hwnds:
            hwnds.append(child)
    except Exception:
        pass
    valid = []
    for hwnd in hwnds:
        try:
            if hwnd and _user32.IsWindow(wintypes.HWND(hwnd)) and hwnd not in valid:
                valid.append(hwnd)
        except Exception:
            continue
    return valid


class DropTarget:
    """把某个 Tk 窗口变成本地文件投放目标。

    回调通过 after_idle 排队执行，避免在窗口过程内重入 Tk 事件循环。
    """

    def __init__(self, widget, on_files=None):
        self.widget = widget
        self.on_files = on_files
        self.installed = False
        self.hwnds = []
        self._hooks = []          # [(hwnd, old_proc, proc_ref)]
        self._old_by_hwnd = {}
        self._pending = []        # 窗口过程内只入队，绝不回调 Tk

    def install(self) -> None:
        if not DND_AVAILABLE:
            raise RuntimeError(LAST_ERROR or "拖拽支持不可用")
        targets = _candidate_hwnds(self.widget)
        if not targets:
            raise RuntimeError("无法获取窗口句柄")
        hooked = 0
        last_error = 0
        for hwnd in targets:
            proc = WNDPROC(self._wnd_proc)
            old = _set_long(wintypes.HWND(hwnd), GWLP_WNDPROC,
                            ctypes.cast(proc, ctypes.c_void_p))
            if not old:
                last_error = ctypes.get_last_error()
                continue
            self._hooks.append((hwnd, old, proc))
            self._old_by_hwnd[hwnd] = ctypes.c_void_p(old)
            _shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)
            self.hwnds.append(hwnd)
            hooked += 1
        if not hooked:
            raise RuntimeError("SetWindowLongPtrW 失败，错误码 %d" % last_error)
        self.installed = True

    def uninstall(self) -> None:
        for hwnd, old, _proc in self._hooks:
            try:
                _shell32.DragAcceptFiles(wintypes.HWND(hwnd), False)
            except Exception:
                pass
            try:
                if old:
                    _set_long(wintypes.HWND(hwnd), GWLP_WNDPROC, ctypes.c_void_p(old))
            except Exception:
                pass
        self._hooks = []
        self._old_by_hwnd = {}
        self.hwnds = []
        self.installed = False

    def take_pending(self) -> list:
        """主线程轮询取走拖入的文件批次。"""
        if not self._pending:
            return []
        batches, self._pending = self._pending, []
        return batches

    # -- 窗口过程 ----------------------------------------------------------
    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_DROPFILES:
            paths = []
            try:
                paths = _query_files(wparam)
            finally:
                try:
                    _shell32.DragFinish(wintypes.HANDLE(wparam))
                except Exception:
                    pass
            if paths:
                # 关键：窗口过程运行在 Tcl 事件循环内部，此时调用任何 Tk API
                # 都会导致进程级 fail-fast 崩溃，因此只做入队，由主线程 after() 取走。
                self._pending.append(paths)
            return 0
        old = self._old_by_hwnd.get(int(hwnd)) if hwnd else None
        return _user32.CallWindowProcW(old, hwnd, msg, wparam, lparam)


def _query_files(hdrop) -> list:
    count = _shell32.DragQueryFileW(wintypes.HANDLE(hdrop), 0xFFFFFFFF, None, 0)
    paths = []
    for i in range(int(count)):
        length = _shell32.DragQueryFileW(wintypes.HANDLE(hdrop), i, None, 0)
        if not length:
            continue
        buf = ctypes.create_unicode_buffer(int(length) + 1)
        if _shell32.DragQueryFileW(wintypes.HANDLE(hdrop), i, buf, int(length) + 1):
            paths.append(buf.value)
    return paths
