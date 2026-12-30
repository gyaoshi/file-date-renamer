#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全局快捷键底层模块（仅 ctypes，不依赖 wxPython 或第三方库）。

后台常驻进程（RenameTime.exe --hotkey）只用到这里的东西：
  * parse_hotkey / format_hotkey  —— "Ctrl+Alt+D" 与 (修饰键, 虚拟键) 互转
  * run_loop                      —— RegisterHotKey + 线程消息循环（可选挂接托盘图标，见 tray.py）
  * foreground_info               —— 当前前台窗口及其焦点控件类名
  * selected_paths(hwnd)          —— 通过 Shell.Application 取资源管理器选中项
  * type_text(text)               —— SendInput(KEYEVENTF_UNICODE) 在光标处输入文本
  * signal_stop / read_pid        —— 停止常驻进程 / 查询状态

设计目标：常驻时内存尽量小、空闲 CPU 为 0，所以不加载 wx，也不开线程，
所有操作都在一个消息循环线程里完成（快捷键触发才干活，平时阻塞等待）。
"""

import ctypes
import ctypes.wintypes as wt
import os
import re
import struct
import time

DEFAULT_HOTKEY = "Ctrl+Alt+D"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_REMOVE = 0x0001
QS_ALLINPUT = 0x04FF
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002

HOTKEY_ID = 0x5254                  # 本进程内唯一的快捷键 ID（'RT'）
MUTEX_NAME = "Local\\RenameTimeHotkeyMutex"
STOP_EVENT_NAME = "Local\\RenameTimeHotkeyStop"


def _instance_suffix():
    """按配置目录（RENAMETIME_HOME 或 %APPDATA%\\RenameTime）派生实例后缀。

    单实例互斥量与停止事件按配置目录区分：正常使用时只有一个目录，行为不变；
    测试或调试用临时目录运行时，不会和真实常驻进程互相抢锁/误发停止信号。
    """
    base = os.environ.get("RENAMETIME_HOME")
    if not base:
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                            "RenameTime")
    base = os.path.normcase(os.path.abspath(base))
    h = 0x811c9dc5
    for ch in base.encode("utf-8", "surrogatepass"):
        h = ((h ^ ch) * 0x01000193) & 0xFFFFFFFF
    return "Local\\RenameTimeHotkey_%08X" % h


def instance_names():
    """返回当前配置目录对应的 (互斥量名, 停止事件名)。"""
    base = _instance_suffix()
    return base + "_Mutex", base + "_Stop"

# run_loop 的返回码（--hotkey 进程退出码）
RC_OK = 0
RC_ALREADY = 2          # 已经有一个常驻进程在跑
RC_CONFLICT = 3         # 快捷键被其他程序占用
RC_INVALID = 4          # 快捷键字符串非法
RC_ERROR = 5

_MODS = (
    ("Ctrl", MOD_CONTROL),
    ("Alt", MOD_ALT),
    ("Shift", MOD_SHIFT),
    ("Win", MOD_WIN),
)
_MOD_ALIASES = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "ctl": MOD_CONTROL,
    "alt": MOD_ALT, "option": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN, "windows": MOD_WIN, "super": MOD_WIN, "meta": MOD_WIN,
}
_VK_NAMES = {}
for _c in range(ord("A"), ord("Z") + 1):
    _VK_NAMES[_c] = chr(_c)
for _c in range(ord("0"), ord("9") + 1):
    _VK_NAMES[_c] = chr(_c)
for _i in range(1, 25):
    _VK_NAMES[0x70 + _i - 1] = "F%d" % _i


def parse_hotkey(text):
    """解析 "Ctrl+Alt+D" → (mods, vk)；非法时抛 ValueError。

    规则：至少包含 Ctrl / Alt / Win 之一（只按 Shift+字母会和正常输入冲突）；
    主键支持 A-Z、0-9、F1-F24；修饰键顺序不限、不区分大小写。
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty hotkey")
    parts = [p.strip() for p in text.split("+")]
    if any(not p for p in parts):
        raise ValueError("empty part in hotkey: %r" % text)
    *mod_parts, key_part = parts
    mods = 0
    for p in mod_parts:
        m = _MOD_ALIASES.get(p.lower())
        if m is None:
            raise ValueError("unknown modifier: %r" % p)
        mods |= m
    key = key_part.strip().upper()
    vk = None
    if len(key) == 1 and (key.isalpha() or key.isdigit()):
        vk = ord(key)
    elif re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", key):
        vk = 0x70 + int(key[1:]) - 1
    if vk is None:
        raise ValueError("unsupported key: %r" % key_part)
    if not (mods & (MOD_CONTROL | MOD_ALT | MOD_WIN)):
        raise ValueError("hotkey needs Ctrl/Alt/Win")
    return mods, vk


def format_hotkey(mods, vk):
    """(mods, vk) → 规范字符串，如 "Ctrl+Alt+D"。"""
    name = _VK_NAMES.get(vk)
    if name is None:
        raise ValueError("unsupported vk: %r" % vk)
    bits = []
    for label, bit in _MODS:
        if mods & bit:
            bits.append(label)
    if not bits:
        raise ValueError("no modifier")
    bits.append(name)
    return "+".join(bits)


def normalize_hotkey(text, default=DEFAULT_HOTKEY):
    """把任意写法规范成 "Ctrl+Alt+D"；非法则返回 default。"""
    try:
        return format_hotkey(*parse_hotkey(text))
    except ValueError:
        try:
            return format_hotkey(*parse_hotkey(default))
        except ValueError:
            return "Ctrl+Alt+D"


# ---------------------------------------------------------------------------
# 进程 / 事件小工具
# ---------------------------------------------------------------------------

def read_pid(path):
    try:
        with open(path, "r", encoding="ascii") as f:
            return int(f.readline().split()[0])
    except (OSError, ValueError, IndexError):
        return 0


def process_alive(pid):
    if pid <= 0:
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    h = k32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wt.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == 259                       # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def signal_stop():
    """通知正在运行的常驻进程退出（通过命名事件）。返回是否找到了常驻进程。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenEventW.restype = wt.HANDLE
    k32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    _mutex_name, stop_event_name = instance_names()
    h = k32.OpenEventW(EVENT_MODIFY_STATE, False, stop_event_name)
    if not h:
        return False
    try:
        k32.SetEvent(h)
        return True
    finally:
        k32.CloseHandle(h)


# ---------------------------------------------------------------------------
# 前台窗口信息
# ---------------------------------------------------------------------------

class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    ]


_U32 = None


def _user32():
    global _U32
    if _U32 is None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        _U32 = u
    return _U32


def _class_name(hwnd):
    if not hwnd:
        return ""
    u = _user32()
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def foreground_info():
    """返回 (前台顶层窗口 HWND, 窗口类名, 焦点控件类名)。"""
    u = _user32()
    fg = u.GetForegroundWindow()
    fg = int(fg) if fg else 0
    cls = _class_name(fg)
    focus_cls = ""
    if fg:
        pid = wt.DWORD()
        tid = u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if tid:
            gti = _GUITHREADINFO()
            gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
            u.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(_GUITHREADINFO)]
            if u.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
                focus_cls = _class_name(gti.hwndFocus)
    return fg, cls, focus_cls


def is_explorer_window(cls):
    return cls in ("CabinetWClass", "ExploreWClass")


def is_text_focus(focus_cls):
    """焦点在可输入文本的控件里（资源管理器地址栏 / 重命名输入框等）。"""
    c = (focus_cls or "").lower()
    return c in ("edit", "richedit", "richedit20w", "richedit20a",
                 "richedit50w", "richeditd2dpt") or c.startswith(("edit", "richedit", "scintilla"))


# ---------------------------------------------------------------------------
# 通过 Shell.Application 读取资源管理器选中项（纯 ctypes 调用 IDispatch）
# ---------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        import uuid
        u = uuid.UUID(text)
        self.Data1 = u.time_low
        self.Data2 = u.time_mid
        self.Data3 = u.time_hi_version
        for i, b in enumerate(u.bytes[8:]):
            self.Data4[i] = b


class _VARIANT(ctypes.Structure):
    # x64 下 VARIANT 为 24 字节：vt(2)+保留(6)+数据(16)
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort),
                ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("data", ctypes.c_byte * 16)]


class _DISPPARAMS(ctypes.Structure):
    _fields_ = [("rgvarg", ctypes.c_void_p), ("rgdispidNamedArgs", ctypes.c_void_p),
                ("cArgs", ctypes.c_uint), ("cNamedArgs", ctypes.c_uint)]


_VT_EMPTY = 0
_VT_NULL = 1
_VT_I2 = 2
_VT_I4 = 3
_VT_BSTR = 8
_VT_DISPATCH = 9
_VT_BOOL = 11
_VT_UI4 = 19
_VT_I8 = 20
_DISPATCH_METHOD = 1
_DISPATCH_PROPERTYGET = 2

_CLSID_SHELL = "13709620-C279-11CE-A49E-444553540000"
_IID_IDISPATCH = "00020400-0000-0000-C000-000000000046"
_IID_NULL = "00000000-0000-0000-0000-000000000000"

_CORE = None


def _core():
    """延迟初始化 ole32/oleaut32 函数原型（仅第一次取选中项时执行）。"""
    global _CORE
    if _CORE is not None:
        return _CORE
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    oleaut32 = ctypes.WinDLL("oleaut32", use_last_error=True)
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                                       ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    oleaut32.SysAllocStringLen.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    oleaut32.SysAllocStringLen.restype = ctypes.c_void_p
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    oleaut32.SysFreeString.restype = None
    _CORE = (ole32, oleaut32, _GUID(_CLSID_SHELL), _GUID(_IID_IDISPATCH), _GUID(_IID_NULL))
    return _CORE


class _ComError(Exception):
    pass


def _vtbl(disp):
    p = ctypes.cast(disp, ctypes.POINTER(ctypes.c_void_p))
    return ctypes.cast(p[0], ctypes.POINTER(ctypes.c_void_p))


def _release(disp):
    if not disp:
        return
    try:
        rel = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_vtbl(disp)[2])
        rel(disp)
    except Exception:
        pass


def _get_dispid(disp, name):
    _ole32, _oleaut32, _cls, _iid, null_iid = _core()
    vt = _vtbl(disp)
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.POINTER(ctypes.c_wchar_p), ctypes.c_uint,
                            wt.DWORD, ctypes.POINTER(ctypes.c_long))(vt[5])
    nm = ctypes.c_wchar_p(name)
    did = ctypes.c_long()
    hr = fn(disp, ctypes.byref(null_iid), ctypes.byref(nm), 1, 0, ctypes.byref(did))
    if hr != 0:
        raise _ComError("GetIDsOfNames(%s) hr=%08x" % (name, hr & 0xffffffff))
    return did.value


def _invoke(disp, name, flags, args=()):
    """调用 IDispatch 方法/属性。支持 int 参数（位置参数），返回 int/str/IDispatch 指针。"""
    _ole32, oleaut32, _cls, _iid, null_iid = _core()
    dispid = _get_dispid(disp, name)
    vt = _vtbl(disp)
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_long,
                            ctypes.c_void_p, wt.DWORD, ctypes.c_ushort,
                            ctypes.POINTER(_DISPPARAMS), ctypes.c_void_p,
                            ctypes.c_void_p, ctypes.c_void_p)(vt[6])
    n = len(args)
    arr = (_VARIANT * max(n, 1))()
    for i, a in enumerate(args):
        # rgvarg 顺序与参数相反：最后一个参数放在 rgvarg[0]
        v = arr[n - 1 - i]
        if isinstance(a, int):
            v.vt = _VT_I4
            ctypes.cast(ctypes.byref(v.data), ctypes.POINTER(ctypes.c_long))[0] = a
        else:
            raise TypeError("unsupported arg %r" % (a,))
    dp = _DISPPARAMS(ctypes.cast(arr, ctypes.c_void_p) if n else None, None, n, 0)
    res = _VARIANT()
    hr = fn(disp, dispid, ctypes.byref(null_iid), 0x400, flags,
            ctypes.byref(dp), ctypes.byref(res), None, None)
    if hr != 0:
        raise _ComError("Invoke(%s) hr=%08x" % (name, hr & 0xffffffff))
    t = res.vt
    if t == _VT_DISPATCH:
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_void_p))[0]
    if t == _VT_BSTR:
        p = ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_void_p))[0]
        try:
            return ctypes.wstring_at(p)
        finally:
            oleaut32.SysFreeString(p)
    if t in (_VT_I4,):
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_long))[0]
    if t == _VT_UI4:
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_ulong))[0]
    if t == _VT_I2:
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_short))[0]
    if t == _VT_I8:
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_longlong))[0]
    if t == _VT_BOOL:
        return ctypes.cast(ctypes.byref(res.data), ctypes.POINTER(ctypes.c_short))[0] != 0
    if t in (_VT_EMPTY, _VT_NULL):
        return None
    return None


def selected_paths(hwnd):
    """返回资源管理器窗口 hwnd 当前选中项的完整路径列表（失败返回空列表）。"""
    if not hwnd:
        return []
    ole32, _oleaut32, clsid, iid, _null = _core()
    hr = ole32.CoInitializeEx(None, 0x2)          # COINIT_APARTMENTTHREADED
    did_init = hr in (0, 1)                       # S_OK / S_FALSE
    shell = None
    wins = None
    out = []
    try:
        p = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid),
                                    ctypes.byref(p))
        if hr != 0 or not p.value:
            return []
        shell = p.value
        wins = _invoke(shell, "Windows", _DISPATCH_METHOD | _DISPATCH_PROPERTYGET)
        if not wins:
            return []
        cnt = _invoke(wins, "Count", _DISPATCH_PROPERTYGET)
        for i in range(int(cnt or 0)):
            w = None
            doc = None
            sel = None
            try:
                w = _invoke(wins, "Item", _DISPATCH_METHOD, (i,))
                if not w:
                    continue
                h = _invoke(w, "HWND", _DISPATCH_PROPERTYGET)
                if h != hwnd:
                    continue
                doc = _invoke(w, "Document", _DISPATCH_PROPERTYGET)
                if not doc:
                    continue
                sel = _invoke(doc, "SelectedItems", _DISPATCH_METHOD)
                if not sel:
                    continue
                n = _invoke(sel, "Count", _DISPATCH_PROPERTYGET)
                for j in range(int(n or 0)):
                    item = None
                    try:
                        item = _invoke(sel, "Item", _DISPATCH_METHOD, (j,))
                        if not item:
                            continue
                        path = _invoke(item, "Path", _DISPATCH_PROPERTYGET)
                        if isinstance(path, str) and path:
                            out.append(path)
                    except Exception:
                        pass
                    finally:
                        _release(item)
            except Exception:
                pass
            finally:
                _release(sel)
                _release(doc)
                _release(w)
        return out
    except Exception:
        return []
    finally:
        _release(wins)
        _release(shell)
        if did_init:
            ole32.CoUninitialize()


# ---------------------------------------------------------------------------
# 模拟键盘输入（在光标处输入任意 Unicode 文本）
# ---------------------------------------------------------------------------

_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


def type_text(text):
    """用 SendInput(KEYEVENTF_UNICODE) 逐字符输入文本（支持中文、任意符号）。"""
    if not text:
        return True
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    u.SendInput.restype = wt.UINT
    raw = text.encode("utf-16-le")
    events = []
    for i in range(0, len(raw), 2):
        code = struct.unpack_from("<H", raw, i)[0]
        events.append(_INPUT(type=INPUT_KEYBOARD,
                             u=_INPUTUNION(ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))))
        events.append(_INPUT(type=INPUT_KEYBOARD,
                             u=_INPUTUNION(ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
    arr = (_INPUT * len(events))(*events)
    sent = u.SendInput(len(events), arr, ctypes.sizeof(_INPUT))
    return sent == len(events)


# ---------------------------------------------------------------------------
# 常驻主循环
# ---------------------------------------------------------------------------

def _write_pid(path):
    if not path:
        return
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write("%d\n" % os.getpid())
        os.replace(tmp, path)
    except OSError:
        pass


def _remove_own_pid(path):
    if not path:
        return
    try:
        if read_pid(path) == os.getpid():
            os.remove(path)
    except OSError:
        pass


def trim_working_set():
    """让系统回收本进程的工作集页面（常驻内存显示可低至 2 MB 左右，私有内存不变）。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wt.HANDLE
        k32.K32EmptyWorkingSet.argtypes = [wt.HANDLE]
        k32.K32EmptyWorkingSet.restype = wt.BOOL
        k32.K32EmptyWorkingSet(k32.GetCurrentProcess())
    except Exception:
        pass


def _write_state(path, active):
    """原子写入快捷键启停状态（hotkey.state：1=已注册，0=已暂停）。"""
    if not path:
        return
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write("1\n" if active else "0\n")
        os.replace(tmp, path)
    except OSError:
        pass


def read_state(path):
    """读 hotkey.state：True=已注册，False=已暂停，None=缺失/不可读。"""
    if not path:
        return None
    try:
        with open(path, "r", encoding="ascii") as f:
            s = f.readline().strip()
        if s == "1":
            return True
        if s == "0":
            return False
    except OSError:
        pass
    return None


def _remove_state(path):
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


class _LoopControl:
    """消息循环内的快捷键控制器：供托盘菜单回调动态暂停/恢复快捷键。"""

    def __init__(self, mods, vk, u32, log, state_path=None):
        self.mods = mods
        self.vk = vk
        self._u32 = u32
        self._log = log
        self._state_path = state_path
        self._registered = False
        self._quit = False

    @property
    def registered(self):
        return self._registered

    @property
    def hotkey_text(self):
        try:
            return format_hotkey(self.mods, self.vk)
        except ValueError:
            return ""

    @property
    def quit_requested(self):
        return self._quit

    def register(self):
        if self._registered:
            return True
        ctypes.set_last_error(0)
        if not self._u32.RegisterHotKey(None, HOTKEY_ID, self.mods | MOD_NOREPEAT, self.vk):
            err = ctypes.get_last_error()
            self._log("RegisterHotKey 失败（%s）err=%d" % (self.hotkey_text, err))
            return False
        self._registered = True
        _write_state(self._state_path, True)
        return True

    def unregister(self):
        if not self._registered:
            return
        try:
            self._u32.UnregisterHotKey(None, HOTKEY_ID)
        except Exception:
            pass
        self._registered = False
        _write_state(self._state_path, False)

    def quit(self):
        self._quit = True


def run_loop(hotkey, on_trigger, pid_path=None, log=None, tray=None, state_path=None):
    """注册全局快捷键并阻塞在消息循环里，每次按下调用 on_trigger()。

    tray 可选：提供 create()/refresh()/destroy() 的托盘图标对象（见 tray.py），
    其窗口消息由本循环的 PeekMessage/DispatchMessage 派发，不额外开线程。
    返回 RC_* 退出码。单实例（命名互斥量）；结束后清理 pid 与状态文件。
    """
    def _log(msg):
        if log is not None:
            try:
                log(msg)
            except Exception:
                pass

    try:
        mods, vk = parse_hotkey(hotkey)
    except ValueError as e:
        _log("快捷键无效 %r: %s" % (hotkey, e))
        return RC_INVALID

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CreateEventW.restype = wt.HANDLE
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.ResetEvent.argtypes = [wt.HANDLE]
    k32.ReleaseMutex.argtypes = [wt.HANDLE]
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.SetPriorityClass.argtypes = [wt.HANDLE, wt.DWORD]
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.WaitForSingleObject.restype = wt.DWORD

    u32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    u32.RegisterHotKey.restype = wt.BOOL
    u32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    u32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    u32.PeekMessageW.restype = wt.BOOL
    u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u32.GetMessageW.restype = ctypes.c_long
    u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u32.DispatchMessageW.restype = ctypes.c_long
    u32.MsgWaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.BOOL,
                                              wt.DWORD, wt.DWORD]
    u32.MsgWaitForMultipleObjects.restype = wt.DWORD

    # 单实例：已有常驻进程则直接退出
    mutex_name, stop_event_name = instance_names()
    k32.SetLastError(0)
    hmutex = k32.CreateMutexW(None, False, mutex_name)
    if not hmutex:
        return RC_ERROR
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        k32.CloseHandle(hmutex)
        _log("已有常驻进程在运行")
        return RC_ALREADY

    hstop = None
    control = None
    try:
        hstop = k32.CreateEventW(None, True, False, stop_event_name)
        if hstop:
            k32.ResetEvent(hstop)

        control = _LoopControl(mods, vk, u32, _log, state_path)
        if not control.register():
            return RC_CONFLICT

        # 先创建线程消息队列，再建托盘图标，最后写 pid 文件：
        # 外部看到 pid 文件时快捷键与托盘图标都已就绪
        msg = wt.MSG()
        u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        if tray is not None:
            try:
                if not tray.create(control):
                    _log("托盘图标创建失败（仅影响托盘菜单，快捷键仍可用）")
            except Exception as e:
                _log("托盘图标创建失败: %r" % (e,))
        _write_pid(pid_path)
        _log("常驻启动 pid=%d 快捷键=%s" % (os.getpid(), format_hotkey(mods, vk)))

        try:
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)   # BELOW_NORMAL
        except Exception:
            pass
        trim_working_set()

        stop_handles = (wt.HANDLE * 1)(hstop) if hstop else None
        running = True
        while running:
            while True:
                if control.quit_requested:
                    running = False
                    break
                r = u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE)
                if not r:
                    break
                if msg.message == WM_HOTKEY:
                    if msg.wParam == HOTKEY_ID:
                        try:
                            on_trigger()
                        except Exception as e:
                            _log("处理快捷键出错: %r" % (e,))
                        finally:
                            trim_working_set()
                elif msg.message == WM_QUIT:
                    running = False
                    break
                else:
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))
            if not running or control.quit_requested:
                break
            if hstop and k32.WaitForSingleObject(hstop, 0) == WAIT_OBJECT_0:
                break
            if hstop:
                u32.MsgWaitForMultipleObjects(1, stop_handles, False, 0xFFFFFFFF, QS_ALLINPUT)
            else:
                r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        on_trigger()
                    except Exception:
                        pass
                elif msg.message == WM_QUIT:
                    break
                else:
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))
        return RC_OK
    finally:
        if tray is not None:
            try:
                tray.destroy()
            except Exception:
                pass
        if control is not None:
            control.unregister()
        else:
            try:
                u32.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass
        _remove_own_pid(pid_path)
        _remove_state(state_path)
        if hstop:
            k32.CloseHandle(hstop)
        k32.ReleaseMutex(hmutex)
        k32.CloseHandle(hmutex)
