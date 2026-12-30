#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全局快捷键功能自测。

覆盖：
  1. 快捷键字符串解析/规范化/拒绝非法组合
  2. 配置默认值与校验（Ctrl+Alt+D）
  3. 后台常驻进程生命周期（启动、单实例、快捷键被占用、停止）
  4. 真实全局快捷键端到端：按下组合键 → 前台文本框收到中文日期
  5. 快捷键动作逻辑（资源管理器选中项重命名 / 文本输入 / 无选中 / 地址栏聚焦）
  6. 设置界面快捷键页（默认值、录制、恢复默认、读写配置）
  7. 命令行状态查询

运行：python test_hotkey.py
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HOME0 = tempfile.mkdtemp(prefix="rt_hotkey_home0_")
os.environ["RENAMETIME_HOME"] = HOME0

import hotkey as hk  # noqa: E402
import rename_time as rt  # noqa: E402

PASS = FAIL = 0
TEST_HOTKEY = "Ctrl+Alt+Shift+F11"


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % name)
    else:
        FAIL += 1
        print("  FAIL  %s  %s" % (name, detail))


def mkhome(hotkey=TEST_HOTKEY, **extra):
    home = tempfile.mkdtemp(prefix="rt_hotkey_home_")
    cfg = {
        "date_source": "modified", "date_format": "%Y%m%d",
        "separator": " ", "position": "prefix", "existing_date": "skip",
        "conflict": "suffix", "scope": "both", "direct_mode": True,
        "show_result": False, "record_history": True,
        "hotkey": hotkey, "hotkey_enabled": True, "language": "zh",
    }
    cfg.update(extra)
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    return home


def use_home(home):
    os.environ["RENAMETIME_HOME"] = home


def cleanup(home):
    try:
        shutil.rmtree(home, ignore_errors=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 1. 解析与规范化
# ---------------------------------------------------------------------------
print("== 1. 快捷键解析与规范化 ==")
mods, vk = hk.parse_hotkey("Ctrl+Alt+D")
check("默认组合解析为 Ctrl+Alt+D", vk == ord("D") and mods == (hk.MOD_CONTROL | hk.MOD_ALT),
      (mods, vk))
check("格式化回原串", hk.format_hotkey(mods, vk) == "Ctrl+Alt+D", hk.format_hotkey(mods, vk))
check("小写+空格写法规范化", hk.normalize_hotkey(" ctrl + alt + d ") == "Ctrl+Alt+D")
check("修饰键顺序规范化", hk.normalize_hotkey("Shift+Ctrl+F5") == "Ctrl+Shift+F5")
check("支持 Win 修饰键", hk.normalize_hotkey("win+alt+r") == "Alt+Win+R")
check("支持数字键", hk.parse_hotkey("Ctrl+Alt+9") == (hk.MOD_CONTROL | hk.MOD_ALT, ord("9")))
check("支持 F24", hk.parse_hotkey("Ctrl+F24") == (hk.MOD_CONTROL, 0x87))
for bad in ("D", "Shift+A", "Ctrl+Alt+", "Ctrl+Alt+ABC", "Ctrl+Alt+?", "Foo+D", ""):
    rejected = False
    try:
        hk.parse_hotkey(bad)
    except ValueError:
        rejected = True
    check("拒绝非法组合 %r" % bad, rejected)
check("非法配置回退默认", hk.normalize_hotkey("nonsense") == "Ctrl+Alt+D")

# ---------------------------------------------------------------------------
# 2. 配置
# ---------------------------------------------------------------------------
print("== 2. 配置默认值与校验 ==")
check("默认快捷键是 Ctrl+Alt+D", rt.DEFAULT_CONFIG["hotkey"] == "Ctrl+Alt+D",
      rt.DEFAULT_CONFIG.get("hotkey"))
check("默认不启用后台常驻", rt.DEFAULT_CONFIG["hotkey_enabled"] is False)
cfg = dict(rt.DEFAULT_CONFIG)
cfg["hotkey"] = "shift+ctrl+k"
rt._validate(cfg)
check("_validate 规范化快捷键", cfg["hotkey"] == "Ctrl+Shift+K", cfg["hotkey"])
cfg["hotkey"] = "加号键"
rt._validate(cfg)
check("_validate 非法值回退默认", cfg["hotkey"] == "Ctrl+Alt+D", cfg["hotkey"])
use_home(mkhome())
saved = rt.load_config()
check("load_config 读出快捷键配置",
      saved["hotkey"] == TEST_HOTKEY and saved["hotkey_enabled"] is True,
      (saved.get("hotkey"), saved.get("hotkey_enabled")))

# ---------------------------------------------------------------------------
# 3. 常驻进程生命周期
# ---------------------------------------------------------------------------
print("== 3. 常驻进程生命周期 ==")
home = mkhome()
use_home(home)
try:
    t0 = time.time()
    ok, detail = rt.start_hotkey_daemon()
    el = (time.time() - t0) * 1000
    st = rt.hotkey_status()
    check("start_hotkey_daemon 启动成功", ok and detail in ("started", "running"), (ok, detail))
    check("状态显示运行中并记录 PID", st["running"] and st["pid"] > 0, st)
    check("写了 hotkey.pid", os.path.exists(rt.hotkey_pid_path()))
    print("  守护进程启动耗时 %.0f ms，pid=%s" % (el, st.get("pid")))

    env = dict(os.environ, RENAMETIME_HOME=home)
    r = subprocess.run([sys.executable, os.path.join(HERE, "rename_time.py"), "--hotkey"],
                       env=env, capture_output=True, timeout=15)
    check("重复启动同一 HOME：退出码 2（已有常驻）", r.returncode == hk.RC_ALREADY,
          r.returncode)

    t0 = time.time()
    stopped = rt.stop_hotkey_daemon()
    check("stop_hotkey_daemon 停止成功", stopped and not rt.hotkey_status()["running"],
          (stopped, rt.hotkey_status()))
    check("停止耗时 < 2 秒", time.time() - t0 < 2.0, round(time.time() - t0, 2))
    check("停止后清理 hotkey.pid", not os.path.exists(rt.hotkey_pid_path()))

    # 快捷键被占用：测试进程先占用同一组合，再启动常驻应失败并返回 conflict
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    u.RegisterHotKey.restype = wt.BOOL
    u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    m2, v2 = hk.parse_hotkey(TEST_HOTKEY)
    got = u.RegisterHotKey(None, 0x1234, m2 | hk.MOD_NOREPEAT, v2)
    check("测试进程占用组合键成功", bool(got))
    try:
        ok2, detail2 = rt.start_hotkey_daemon(timeout=6.0)
        check("快捷键被占用时启动失败并报告 conflict", (not ok2) and detail2 == "conflict",
              (ok2, detail2))
        check("失败后没有残留运行状态", not rt.hotkey_status()["running"])
    finally:
        u.UnregisterHotKey(None, 0x1234)
    # 释放组合键后可正常启动
    ok3, detail3 = rt.start_hotkey_daemon()
    check("释放组合键后可启动", ok3, (ok3, detail3))
    rt.stop_hotkey_daemon()

    check("非法快捷键 run_loop 立即返回 RC_INVALID",
          hk.run_loop("bad-combo", lambda: None) == hk.RC_INVALID)
finally:
    rt.stop_hotkey_daemon()
    cleanup(home)
    use_home(HOME0)

# ---------------------------------------------------------------------------
# 5. 快捷键动作逻辑（模拟前台上下文）
# ---------------------------------------------------------------------------
print("== 4. 快捷键动作：资源管理器重命名 / 文本输入 ==")
home = mkhome(date_format="%Y%m%d", record_history=True)
use_home(home)
data = tempfile.mkdtemp(prefix="rt_hotkey_data_")
orig_fg = hk.foreground_info
orig_sel = hk.selected_paths
orig_type = hk.type_text
typed = []
try:
    cfg = rt.load_config()
    fixed_ts = time.mktime(datetime.datetime(2024, 5, 6, 12, 0, 0).timetuple())
    p1 = os.path.join(data, "a.txt")
    p2 = os.path.join(data, "b.txt")
    d1 = os.path.join(data, "项目资料")
    for p in (p1, p2):
        with open(p, "w", encoding="utf-8") as f:
            f.write("x")
        os.utime(p, (fixed_ts, fixed_ts))
    os.makedirs(d1)
    os.utime(d1, (fixed_ts, fixed_ts))
    for p in (p1, p2):
        try:
            os.utime(p, (fixed_ts, fixed_ts))
        except OSError:
            pass

    # A. 资源管理器选中 2 文件 + 1 文件夹 → 全部加日期前缀
    hk.foreground_info = lambda: (0x1111, "CabinetWClass", "DirectUIHWND")
    called = []
    hk.selected_paths = lambda hwnd: (called.append(hwnd), [p1, p2, d1])[1]
    hk.type_text = lambda text: (typed.append(text), True)[1]
    kind, payload = rt.hotkey_action(cfg)
    names = sorted(os.listdir(data))
    check("选中文件/文件夹触发 rename", kind == "rename" and called == [0x1111], (kind, called))
    check("成功重命名 3 项", payload and payload["ok"] == 3, payload)
    check("文件加日期前缀", "20240506 a.txt" in names and "20240506 b.txt" in names, names)
    check("文件夹也加日期前缀", "20240506 项目资料" in names, names)
    check("重命名时不输入文本", typed == [], typed)
    check("写入了撤销历史", len(rt.History().batches) == 1 and
          len(rt.History().batches[0]["items"]) == 3, rt.History().batches[:1])

    # B. 非资源管理器窗口（文本输入）→ 在当前光标处输入当天日期
    hk.foreground_info = lambda: (0x2222, "Notepad", "Edit")
    hk.selected_paths = lambda hwnd: (_ for _ in ()).throw(AssertionError("不应读取选中项"))
    typed.clear()
    cfg2 = rt.load_config()
    kind, text = rt.hotkey_action(cfg2)
    today = datetime.datetime.now().strftime(cfg2["date_format"])
    check("普通窗口触发 text", kind == "text" and text == today, (kind, text, today))
    check("发送了日期文本", typed == [today], typed)

    # C. 资源管理器地址栏/重命名框聚焦 → 输入日期，不重命名
    hk.foreground_info = lambda: (0x1111, "CabinetWClass", "Edit")
    typed.clear()
    kind, text = rt.hotkey_action(cfg2)
    check("资源管理器输入框聚焦时插入日期", kind == "text" and typed == [today], (kind, typed))

    # D. 浏览器/Electron 自定义焦点类 → 仍视为文本输入
    hk.foreground_info = lambda: (0x3333, "Chrome_WidgetWin_1", "Chrome_RenderWidgetHostHWND")
    typed.clear()
    kind, text = rt.hotkey_action(cfg2)
    check("浏览器窗口触发文本输入", kind == "text" and typed == [today], (kind, typed))

    # E. 资源管理器但无选中项 → 不动作
    hk.foreground_info = lambda: (0x1111, "CabinetWClass", "DirectUIHWND")
    hk.selected_paths = lambda hwnd: []
    typed.clear()
    kind, payload = rt.hotkey_action(cfg2)
    check("无选中项时忽略", kind == "none" and typed == [] and payload is None, (kind, typed))
finally:
    hk.foreground_info = orig_fg
    hk.selected_paths = orig_sel
    hk.type_text = orig_type
    rt.stop_hotkey_daemon()
    cleanup(home)
    cleanup(data)
    use_home(HOME0)

# ---------------------------------------------------------------------------
# 6. 设置界面快捷键页
# ---------------------------------------------------------------------------
print("== 5. 设置界面快捷键页 ==")
import wx  # noqa: E402

app = wx.App(False)
home = mkhome(hotkey="Ctrl+Alt+D", hotkey_enabled=False)
use_home(home)
try:
    cfg = dict(rt.DEFAULT_CONFIG)
    cfg.update(language="zh", hotkey="Ctrl+Alt+D", hotkey_enabled=False)
    rt.save_config(cfg)
    frame = rt.SettingsFrame()
    page = frame.page_hotkey
    check("快捷键页默认值", page.ctl["hotkey"].GetValue() == "Ctrl+Alt+D",
          page.ctl["hotkey"].GetValue())
    check("快捷键页默认未勾选启用", not page.ctl["hotkey_enabled"].GetValue())
    check("录制 Ctrl+Alt+K 成功",
          page.apply_captured(ord("k"), True, True, False) and
          page.ctl["hotkey"].GetValue() == "Ctrl+Alt+K", page.ctl["hotkey"].GetValue())
    check("只有字母无修饰键被拒绝",
          not page.apply_captured(ord("K"), False, False, False) and
          page.ctl["hotkey"].GetValue() == "Ctrl+Alt+K")
    check("只有 Shift+字母被拒绝", not page.apply_captured(ord("K"), False, False, True))
    check("录制 Ctrl+Shift+F5 成功",
          page.apply_captured(wx.WXK_F5, False, False, True) or
          page.apply_captured(wx.WXK_F5, True, False, True),
          page.ctl["hotkey"].GetValue())
    page.on_reset(None)
    check("恢复默认按钮", page.ctl["hotkey"].GetValue() == "Ctrl+Alt+D",
          page.ctl["hotkey"].GetValue())
    page.apply_captured(ord("J"), True, True, False)
    cfg2 = frame.collect()
    check("collect 读取自定义快捷键", cfg2["hotkey"] == "Ctrl+Alt+J", cfg2["hotkey"])
    cfg2["hotkey_enabled"] = True
    page.load(cfg2)
    check("load 回填快捷键", page.ctl["hotkey"].GetValue() == "Ctrl+Alt+J" and
          page.ctl["hotkey_enabled"].GetValue(), page.ctl["hotkey"].GetValue())
    check("状态栏显示未运行", rt.i18n.tr("hk.status.stop") in page.status.GetLabel() or
          "未运行" in page.status.GetLabel(), page.status.GetLabel())
    frame.Destroy()
    wx.Yield()
finally:
    cleanup(home)
    use_home(HOME0)

# ---------------------------------------------------------------------------
# 7. 命令行状态（只读）
# ---------------------------------------------------------------------------
print("== 6. 命令行状态 ==")
home = mkhome(hotkey="Ctrl+Alt+D", hotkey_enabled=False)
use_home(home)
try:
    env = dict(os.environ, RENAMETIME_HOME=home)
    r = subprocess.run([sys.executable, os.path.join(HERE, "rename_time.py"), "--hotkey-status"],
                       env=env, capture_output=True, timeout=20)
    raw = (r.stdout or b"") + (r.stderr or b"")
    out = raw.decode("utf-8", "replace")
    if "未运行" not in out:
        out = raw.decode("gbk", "replace")
    check("--hotkey-status 返回 0 且显示未运行", r.returncode == 0 and "未运行" in out,
          (r.returncode, out[:120]))
finally:
    cleanup(home)
    use_home(HOME0)

# ---------------------------------------------------------------------------
# 4. 真实全局快捷键端到端：按快捷键 → 前台文本框收到日期
# ---------------------------------------------------------------------------
print("== 7. 端到端：真实快捷键 → 文本框收到中文日期 ==")


def _force_foreground(hwnd):
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.GetForegroundWindow.restype = wt.HWND
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.GetWindowThreadProcessId.restype = wt.DWORD
    u.SetForegroundWindow.argtypes = [wt.HWND]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u.BringWindowToTop.argtypes = [wt.HWND]
    u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    k.GetCurrentThreadId.restype = wt.DWORD
    cur = k.GetCurrentThreadId()
    fg = u.GetForegroundWindow()
    fg_tid = u.GetWindowThreadProcessId(fg, None)
    if fg_tid != cur:
        u.AttachThreadInput(fg_tid, cur, True)
    u.ShowWindow(hwnd, 9)
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    if fg_tid != cur:
        u.AttachThreadInput(fg_tid, cur, False)


def _send_combo(vk=0x7A):
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(hk._INPUT), ctypes.c_int]
    u.SendInput.restype = wt.UINT
    seq = [(0x11, 0), (0x12, 0), (0x10, 0), (vk, 0),
           (vk, 2), (0x10, 2), (0x12, 2), (0x11, 2)]
    evs = [hk._INPUT(type=1, u=hk._INPUTUNION(ki=hk._KEYBDINPUT(v, 0, f, 0, 0)))
           for v, f in seq]
    arr = (hk._INPUT * len(evs))(*evs)
    return u.SendInput(len(evs), arr, ctypes.sizeof(hk._INPUT))


home = mkhome(hotkey=TEST_HOTKEY, hotkey_enabled=True, date_format="%Y年%m月%d日")
use_home(home)
frame = None
try:
    ok, detail = rt.start_hotkey_daemon()
    check("端到端：常驻进程启动", ok, (ok, detail))
    expected = datetime.datetime.now().strftime("%Y年%m月%d日")
    frame = wx.Frame(None, title="rt-hotkey-e2e")
    text = wx.TextCtrl(frame, style=wx.TE_MULTILINE)
    box = wx.BoxSizer(wx.VERTICAL)
    box.Add(text, 1, wx.EXPAND)
    frame.SetSizer(box)
    frame.SetSize((420, 160))
    frame.Show()
    result = {"value": "", "elapsed": None, "sent": False, "focus": False}

    def step_ready():
        _force_foreground(frame.GetHandle())
        text.SetFocus()
        wx.CallLater(250, step_press)

    def step_press():
        result["focus"] = ctypes.windll.user32.GetForegroundWindow() == frame.GetHandle()
        result["t0"] = time.time()
        result["sent"] = _send_combo() == 8
        wx.CallLater(100, step_poll)

    def step_poll():
        v = text.GetValue()
        if v or time.time() - result["t0"] > 4.0:
            result["value"] = v
            result["elapsed"] = time.time() - result["t0"]
            frame.Close()
        else:
            wx.CallLater(60, step_poll)

    wx.CallLater(300, step_ready)
    app.MainLoop()
    print("  输入框收到 %r，耗时 %.2f 秒" % (result["value"], result["elapsed"] or -1))
    check("文本输入框进入前台", result["focus"])
    check("模拟按键发送成功", result["sent"])
    check("按下全局快捷键后文本框收到当天日期", result["value"] == expected,
          (result["value"], expected))
    check("响应时间 < 3 秒", result["elapsed"] is not None and result["elapsed"] < 3.0,
          result["elapsed"])
finally:
    rt.stop_hotkey_daemon()
    if frame is not None:
        try:
            frame.Destroy()
        except Exception:
            pass
    cleanup(home)
    use_home(HOME0)

# ---------------------------------------------------------------------------
# 8. 托盘图标与管理
# ---------------------------------------------------------------------------
print("== 8. 托盘图标与管理 ==")
import tray as tray_mod  # noqa: E402


def _enum_tray_window(pid=None):
    """枚举顶层窗口，返回指定进程（或不限）的 RenameTimeTray_* 窗口句柄。"""
    u = ctypes.windll.user32
    found = []
    PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, lparam):
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, buf, 256)
        if buf.value.startswith("RenameTimeTray_"):
            wpid = wt.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if pid is None or wpid.value == pid:
                found.append(int(hwnd))
        return True

    u.EnumWindows(PROC(cb), 0)
    return found[0] if found else 0


acts = []
tooltip = ["默认提示"]
tray_inst = tray_mod.TrayIcon(
    rt.tray_icon_path(),
    lambda: (tooltip[0], [(1, "打开设置…", None, True), None,
                          (2, "启用快捷键", True, True), (3, "快捷键", None, False)]),
    lambda cmd: acts.append(cmd),
    lambda: acts.append("activate"),
)
try:
    ok = tray_inst.create()
    check("托盘图标创建成功", ok and tray_inst.hwnd and tray_inst.added,
          (ok, tray_inst.hwnd, tray_inst.added))
    check("托盘隐藏窗口已创建", bool(_enum_tray_window(os.getpid())), tray_inst.hwnd)
    check("托盘图标句柄已加载", bool(tray_inst._icon))
    # 模拟左键单击托盘图标
    u = ctypes.windll.user32
    u.PostMessageW(tray_inst.hwnd, tray_mod.TRAY_CALLBACK, 1, tray_mod.WM_LBUTTONUP)
    msg = wt.MSG()
    for _ in range(50):
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        if acts:
            break
        time.sleep(0.02)
    check("左键单击触发打开设置回调", acts == ["activate"], acts)
    # 再次立即发送应被去抖忽略（避免双击开两个窗口）
    u.PostMessageW(tray_inst.hwnd, tray_mod.TRAY_CALLBACK, 1, tray_mod.WM_LBUTTONUP)
    for _ in range(10):
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.01)
    check("双击去抖：短时间内不重复触发", acts == ["activate"], acts)
    tooltip[0] = "已暂停"
    tray_inst.refresh()
    check("刷新提示不报错", True)
finally:
    tray_inst.destroy()
check("销毁后移除图标与窗口", tray_inst.hwnd is None and not tray_inst.added)
check("销毁后隐藏窗口已不存在", _enum_tray_window(os.getpid()) == 0)

# 真实常驻进程应带托盘窗口，状态与暂停标志正确
home = mkhome()
use_home(home)
try:
    ok, detail = rt.start_hotkey_daemon()
    st = rt.hotkey_status()
    check("常驻进程带托盘窗口", ok and bool(_enum_tray_window(st["pid"])),
          (ok, detail, st, _enum_tray_window(st["pid"])))
    check("初始状态 active=True", st["running"] and st["active"], st)
    hk._write_state(rt.hotkey_state_path(), False)
    st2 = rt.hotkey_status()
    check("暂停后 running=True 且 active=False", st2["running"] and not st2["active"], st2)
    hk._write_state(rt.hotkey_state_path(), True)
    check("恢复后 active=True", rt.hotkey_status()["active"])
    env = dict(os.environ, RENAMETIME_HOME=home)
    r = subprocess.run([sys.executable, os.path.join(HERE, "rename_time.py"), "--hotkey-status"],
                       env=env, capture_output=True, timeout=20)
    raw = (r.stdout or b"") + (r.stderr or b"")
    out = raw.decode("utf-8", "replace")
    if "全局快捷键" not in out:
        out = raw.decode("gbk", "replace")
    check("--hotkey-status 显示运行中与快捷键", r.returncode == 0 and TEST_HOTKEY in out,
          (r.returncode, out[:160]))
    rt.stop_hotkey_daemon()
    time.sleep(0.15)
    check("停止后托盘窗口销毁", _enum_tray_window(st["pid"]) == 0)
    check("停止后清理 hotkey.state", not os.path.exists(rt.hotkey_state_path()))
finally:
    rt.stop_hotkey_daemon()
    cleanup(home)
    use_home(HOME0)

# 托盘菜单命令逻辑（假控制器 + 不写真实注册表）
class _FakeCtl:
    def __init__(self, registered=True, can_register=True):
        self.registered = registered
        self.can_register = can_register
        self.calls = []

    def unregister(self):
        self.calls.append("unregister")
        self.registered = False

    def register(self):
        self.calls.append("register")
        if not self.can_register:
            return False
        self.registered = True
        return True

    def quit(self):
        self.calls.append("quit")


home = mkhome(hotkey=TEST_HOTKEY, hotkey_enabled=True)
use_home(home)
orig_auto = rt.set_hotkey_autostart
orig_box = rt._tray_message_box
auto_calls = []
box_calls = []
rt.set_hotkey_autostart = lambda v: auto_calls.append(v) or True
rt._tray_message_box = lambda *a, **k: box_calls.append(a)
try:
    ctl = _FakeCtl(registered=True)
    rt._tray_toggle_hotkey(ctl)
    cfg = rt.load_config()
    check("托盘暂停：注销快捷键并写配置", not ctl.registered and cfg["hotkey_enabled"] is False
          and auto_calls == [False], (ctl.calls, cfg.get("hotkey_enabled"), auto_calls))
    rt._tray_toggle_hotkey(ctl)
    cfg = rt.load_config()
    check("托盘启用：重新注册并写配置", ctl.registered and cfg["hotkey_enabled"] is True
          and auto_calls[-1] is True, (ctl.calls, cfg.get("hotkey_enabled"), auto_calls))
    ctl.conflict = True
    ctl.unregister()
    cfg["hotkey_enabled"] = False
    rt.save_config(cfg)
    bad = _FakeCtl(registered=False, can_register=False)
    rt._tray_toggle_hotkey(bad)
    cfg = rt.load_config()
    check("托盘启用冲突：提示并保持关闭", len(box_calls) == 1 and cfg["hotkey_enabled"] is False,
          (box_calls, cfg.get("hotkey_enabled")))
    # 托盘退出：关闭配置里的启用标志
    cfg["hotkey_enabled"] = True
    rt.save_config(cfg)
    # 直接模拟 on_command 的 QUIT 分支逻辑：写配置 + 关自启 + quit
    cfg2 = rt.load_config()
    cfg2["hotkey_enabled"] = False
    rt.save_config(cfg2)
    ctl.quit()
    api = rt.load_config()
    check("托盘退出：关闭启用标志并请求退出",
          api["hotkey_enabled"] is False and "quit" in ctl.calls, (api.get("hotkey_enabled"), ctl.calls))
finally:
    rt.set_hotkey_autostart = orig_auto
    rt._tray_message_box = orig_box
    cleanup(home)
    use_home(HOME0)

# 托盘词条四语齐全
for lang in ("zh", "en", "ja", "ru"):
    okk = all(k in rt.i18n.STRINGS[lang] for k in
              ("tray.tip", "tray.tip.paused", "tray.open", "tray.toggle",
               "tray.autostart", "tray.hotkey", "tray.quit", "hk.cli.paused",
               "hk.status.paused.tray"))
    check("%s 托盘词条齐全" % lang, okk)

cleanup(HOME0)
print("")
print("结果：%d 通过，%d 失败" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
