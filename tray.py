#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统托盘图标（纯 ctypes，不依赖 wxPython 或第三方库）。

后台常驻进程（--hotkey）用它把自己显示在右下角通知区域，并提供右键菜单：
  * create()   —— 注册隐藏窗口类、创建隐藏窗口、Shell_NotifyIconW(NIM_ADD) 添加图标
  * refresh()  —— 按回调重新生成提示文字并 NIM_MODIFY 更新
  * destroy()  —— NIM_DELETE 移除图标、销毁窗口与图标句柄

所有消息（右键菜单请求、左键点击、任务栏重建）都走同一个隐藏窗口的 WndProc。
进程本身的线程消息循环（见 hotkey.run_loop）通过 PeekMessage/DispatchMessage
把窗口消息派发到这里，不需要额外线程，空闲时没有 CPU 开销。
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

WM_APP = 0x8000
TRAY_CALLBACK = WM_APP + 20         # 托盘回调消息
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04

MF_STRING = 0x0000
MF_CHECKED = 0x0008
MF_GRAYED = 0x0001
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50
IDI_APPLICATION = 32512

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT,
                             ctypes.c_size_t, ctypes.c_ssize_t)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wt.HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


_U32 = None
_SHELL32 = None


def _user32():
    global _U32
    if _U32 is not None:
        return _U32
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k.GetModuleHandleW.restype = wt.HMODULE
    u.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    u.RegisterClassExW.restype = wt.ATOM
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
    u.CreateWindowExW.restype = wt.HWND
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u.DefWindowProcW.restype = ctypes.c_ssize_t
    u.DestroyWindow.argtypes = [wt.HWND]
    u.DestroyWindow.restype = wt.BOOL
    u.DestroyIcon.argtypes = [wt.HICON]
    u.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int,
                             ctypes.c_int, wt.UINT]
    u.LoadImageW.restype = wt.HANDLE
    u.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    u.LoadIconW.restype = wt.HICON
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    u.SetForegroundWindow.argtypes = [wt.HWND]
    u.CreatePopupMenu.restype = wt.HMENU
    u.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    u.AppendMenuW.restype = wt.BOOL
    u.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wt.HWND, ctypes.c_void_p]
    u.TrackPopupMenu.restype = ctypes.c_int
    u.DestroyMenu.argtypes = [wt.HMENU]
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    u.RegisterWindowMessageW.restype = wt.UINT
    u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u.FindWindowW.restype = wt.HWND
    _U32 = u
    return u


def _shell32():
    global _SHELL32
    if _SHELL32 is not None:
        return _SHELL32
    s = ctypes.WinDLL("shell32", use_last_error=True)
    s.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    s.Shell_NotifyIconW.restype = wt.BOOL
    s.ExtractIconExW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.HICON),
                                 ctypes.POINTER(wt.HICON), wt.UINT]
    s.ExtractIconExW.restype = wt.UINT
    _SHELL32 = s
    return s


_INSTANCE_SEQ = [0]


class TrayIcon:
    """一个托盘图标 + 右键菜单。

    get_menu()   -> (tooltip, items)；items 每项为 None（分隔线）或
                    (cmd_id, label, checked, enabled)，checked 为 None 表示普通项。
    on_command(cmd_id) —— 用户在菜单中选择了一项。
    on_activate()      —— 左键单击图标。
    extra（关键字参数）会原样传给回调，方便调用方把控制器等对象传进去。
    """

    def __init__(self, icon_path, get_menu, on_command, on_activate=None,
                 log=None, **extra):
        self.icon_path = icon_path
        self._get_menu = get_menu
        self._on_command = on_command
        self._on_activate = on_activate
        self._log = log or (lambda m: None)
        self.extra = extra
        self._u = _user32()
        self._sh = _shell32()
        self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k.GetModuleHandleW.restype = wt.HMODULE
        self._k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        self._hwnd = None
        self._icon = None
        self._own_icon = False
        self._added = False
        self._proc_ref = None
        self._class_name = None
        self._taskbar_msg = 0
        self._last_activate = 0.0
        self._last_menu = 0.0
        self.control = None

    # ------------------------------------------------------------------ 生命周期
    def create(self, control=None):
        """创建隐藏窗口并添加托盘图标。成功返回 True（图标添加失败也保留窗口）。

        control 会保存到 self.control，供菜单回调（on_command）操作快捷键启停/退出。
        """
        self.control = control
        if self._hwnd:
            return True
        u = self._u
        hinst = self._k.GetModuleHandleW(None)
        _INSTANCE_SEQ[0] += 1
        self._class_name = "RenameTimeTrayWnd_%d_%x" % (_INSTANCE_SEQ[0], id(self) & 0xFFFF)
        self._proc_ref = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = self._proc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        if not u.RegisterClassExW(ctypes.byref(wc)):
            self._log("RegisterClassExW 失败 err=%d" % ctypes.get_last_error())
            return False
        hwnd = u.CreateWindowExW(0, self._class_name,
                                 "RenameTimeTray_%d" % os.getpid(), 0,
                                 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self._log("CreateWindowExW 失败 err=%d" % ctypes.get_last_error())
            return False
        self._hwnd = int(hwnd)
        self._taskbar_msg = int(u.RegisterWindowMessageW("TaskbarCreated") or 0)
        self._load_icon()
        self._add_icon()
        return True

    def destroy(self):
        """移除图标并销毁窗口。可重复调用。"""
        self._delete_icon()
        if self._hwnd:
            try:
                self._u.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None
        if self._icon:
            if self._own_icon:
                try:
                    self._u.DestroyIcon(self._icon)
                except Exception:
                    pass
            self._icon = None
        self._added = False

    # ------------------------------------------------------------------ 图标与提示
    def _load_icon(self):
        u = self._u
        cx = u.GetSystemMetrics(SM_CXSMICON) or 16
        cy = u.GetSystemMetrics(SM_CYSMICON) or 16
        path = self.icon_path
        if path and os.path.exists(path):
            h = u.LoadImageW(None, path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            if h:
                self._icon = int(h)
                self._own_icon = True
                return
        # 回退 1：从当前 exe 提取内嵌图标（--icon 打包进去的）
        try:
            large = wt.HICON()
            small = wt.HICON()
            n = self._sh.ExtractIconExW(sys.executable, 0, ctypes.byref(large),
                                        ctypes.byref(small), 1)
            if n > 0 and small.value:
                if large.value:
                    u.DestroyIcon(large)
                self._icon = int(small.value)
                self._own_icon = True
                return
            if large.value:
                u.DestroyIcon(large)
        except Exception:
            pass
        # 回退 2：系统通用程序图标（共享句柄，不可销毁）
        try:
            self._icon = int(u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION)) or 0)
            self._own_icon = False
        except Exception:
            self._icon = 0

    def _make_nid(self, tip="", flags=None):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = flags if flags is not None else (NIF_MESSAGE | NIF_ICON | NIF_TIP)
        nid.uCallbackMessage = TRAY_CALLBACK
        nid.hIcon = self._icon or 0
        text = (tip or "")[:127]
        nid.szTip = text
        return nid

    def _add_icon(self):
        if not self._hwnd:
            return False
        tip = ""
        try:
            tip = self._get_menu()[0] or ""
        except Exception:
            pass
        nid = self._make_nid(tip)
        ok = bool(self._sh.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        if not ok:
            # Explorer 可能尚未准备好（刚启动/刚重建任务栏）：稍等重试一次
            time.sleep(0.15)
            ok = bool(self._sh.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._added = ok
        if not ok:
            self._log("Shell_NotifyIconW(NIM_ADD) 失败 err=%d" % ctypes.get_last_error())
        return ok

    def _delete_icon(self):
        if self._hwnd and self._added:
            nid = self._make_nid()
            try:
                self._sh.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            self._added = False

    def refresh(self):
        """重新读取菜单文案并更新图标提示（不重建图标）。"""
        if not self._hwnd or not self._added:
            return
        try:
            tip = self._get_menu()[0] or ""
        except Exception:
            return
        nid = self._make_nid(tip, flags=NIF_TIP)
        self._sh.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    # ------------------------------------------------------------------ 菜单
    def _show_menu(self):
        now = time.time()
        if now - self._last_menu < 0.25:
            return
        self._last_menu = now
        u = self._u
        try:
            tip, items = self._get_menu()
        except Exception as e:
            self._log("生成托盘菜单失败: %r" % (e,))
            return
        try:
            nid = self._make_nid(tip, flags=NIF_TIP)
            self._sh.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass
        hmenu = u.CreatePopupMenu()
        if not hmenu:
            return
        try:
            for it in items:
                if it is None:
                    u.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    continue
                cmd, label, checked, enabled = it
                flags = MF_STRING
                if checked:
                    flags |= MF_CHECKED
                if not enabled:
                    flags |= MF_GRAYED
                u.AppendMenuW(hmenu, flags, int(cmd), str(label))
            pt = wt.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(self._hwnd)
            cmd = u.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                   pt.x, pt.y, 0, self._hwnd, None)
            u.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(hmenu)
        if cmd:
            try:
                self._on_command(int(cmd))
            except Exception as e:
                self._log("托盘菜单命令 %r 出错: %r" % (cmd, e))
            self.refresh()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            u = self._u
            if self._taskbar_msg and msg == self._taskbar_msg:
                # 资源管理器重启后任务栏图标会丢失，重新添加
                self._added = False
                self._add_icon()
                return 0
            if msg == TRAY_CALLBACK:
                ev = int(lparam) & 0xFFFF
                if ev == WM_LBUTTONUP:
                    now = time.time()
                    if now - self._last_activate > 0.6:
                        self._last_activate = now
                        if self._on_activate:
                            self._on_activate()
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu()
                return 0
            if msg == WM_DESTROY:
                self._delete_icon()
                return 0
        except Exception as e:
            try:
                self._log("托盘窗口回调出错: %r" % (e,))
            except Exception:
                pass
            return 0
        return self._u.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ------------------------------------------------------------------ 查询（测试用）
    @property
    def hwnd(self):
        return self._hwnd

    @property
    def added(self):
        return self._added

    @property
    def class_name(self):
        return self._class_name
