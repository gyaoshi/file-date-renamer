#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RenameTime — Windows 右键菜单「文件日期重命名」工具
====================================================

功能概述
--------
把文件/文件夹重命名为「日期 + 原文件名」，例如：

    某某文件.pdf（创建于 2015-10-10）  →  20151010 某某文件.pdf

在资源管理器中选中一个或多个文件/文件夹，右键 → 「添加日期前缀」即可批量处理。
双击运行本程序（或运行时不带参数）打开「设置界面」，可配置：

  * 日期来源：创建日期 / 修改日期 / 访问日期
  * 日期格式：20151010、2015-10-10、2015_10_10、2015年10月10日 …（支持 strftime 自定义）
  * 是否包含时间：不包含 / 时分 / 时分秒
  * 日期与文件名之间的分隔符、日期在前还是在后
  * 已有日期前缀的处理：跳过 / 替换 / 仍然添加
  * 文件名冲突处理：自动加序号 / 跳过
  * 只处理文件 / 只处理文件夹 / 两者；是否递归子文件夹；是否包含隐藏文件
  * 追加序号；排除指定扩展名
  * 右键菜单显示文字；是否同时注册「文件夹空白处」右键
  * 撤销最近的批量重命名（保留最近 50 批历史）

命令行用法
----------
    rename_time.exe                 打开设置界面
    rename_time.exe --run 文件...   右键菜单调用（按设置直接执行或弹预览）
    rename_time.exe 文件...         把文件拖到 exe 上：打开预览窗口
    rename_time.exe --register      注册右键菜单
    rename_time.exe --unregister    注销右键菜单
    rename_time.exe --status        查看注册状态
    rename_time.exe --undo          撤销最近一批重命名

注册位置为 HKCU\\Software\\Classes（每用户），无需管理员权限。
多选文件时通过 MultiSelectModel=Player + "%*" 一次性传入所有选中项。
"""

import argparse
import datetime
import json
import os
import re
import shlex
import sys
import time

import i18n
import hotkey as hk
import tray as tray_ui

APP_NAME = "RenameTime"
APP_VERSION = "1.6.0"
VERB_KEY_NAME = "RenameTime"            # 注册表 verb 键名（保持 ASCII）
MAX_HISTORY = 50


def default_verb_text():
    """右键菜单默认文案（随界面语言变化）。"""
    return i18n.tr("verb.default")

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    # 基本
    "date_source": "created",           # created | modified | accessed
    "date_format": "%Y%m%d",            # strftime 格式
    "include_time": "none",             # none | hm | hms
    "time_sep": "_",                    # 日期与时间的连接符
    "separator": " ",                   # 日期与原名之间的分隔符
    "position": "prefix",               # prefix | suffix
    # 高级
    "existing_date": "skip",            # skip | replace | add
    "conflict": "suffix",               # suffix | skip
    "scope": "both",                    # both | files | folders
    "recursive": False,                 # 文件夹是否递归处理内部内容
    "include_hidden": False,            # 是否处理隐藏/系统文件
    "sequence": False,                  # 是否追加序号
    "seq_digits": 3,                    # 序号位数
    "seq_sep": "_",                     # 日期与序号之间的连接符
    "exclude_exts": "",                 # 排除的扩展名，如 ".lnk, .tmp"
    # 运行方式
    "direct_mode": True,                # 右键菜单点击后直接执行（不弹预览）
    "show_result": True,                # 执行后显示结果窗口
    # 历史
    "record_history": True,             # 是否记录重命名历史（用于撤销）
    # 右键菜单
    "verb_text": "",                    # 菜单显示文字（留空则跟随界面语言）
    "register_background": False,       # 是否注册「文件夹空白处」右键
    # 全局快捷键
    "hotkey": hk.DEFAULT_HOTKEY,        # 全局快捷键，如 Ctrl+Alt+D
    "hotkey_enabled": False,            # 是否启用后台常驻（同时写入开机自启动）
    # 语言
    "language": i18n.DEFAULT_LANG,      # 界面语言 zh / en / ja / ru
}

# 日期格式预设：(date_format, include_time, time_sep)
# 下拉框里显示的示例文字按当前界面语言动态生成（见 format_preset_label）
FORMAT_PRESETS = [
    ("%Y%m%d", "none", "_"),
    ("%Y-%m-%d", "none", "_"),
    ("%Y_%m_%d", "none", "_"),
    ("%Y.%m.%d", "none", "_"),
    ("%Y年%m月%d日", "none", "_"),
    ("%y%m%d", "none", "_"),
    ("%Y%m%d", "hm", "_"),
    ("%Y-%m-%d", "hms", " "),
]

SAMPLE_DT = datetime.datetime(2015, 10, 10, 14, 30, 5)


def sample_file_name():
    return i18n.tr("sample.file_name")


def sample_dir_name():
    return i18n.tr("sample.dir_name")


def format_preset_label(date_format, time_mode, time_sep):
    """把预设渲染成当前语言下的示例文字，如「20151010 Sample Document.pdf」。"""
    cfg = {"date_format": date_format, "include_time": time_mode, "time_sep": time_sep}
    return "%s %s" % (build_stamp(SAMPLE_DT, cfg), sample_file_name())


def format_preset_choices():
    return [format_preset_label(*spec) for spec in FORMAT_PRESETS]


def app_dir():
    """配置/历史/日志目录。可用环境变量 RENAMETIME_HOME 覆盖（便于测试）。"""
    home = os.environ.get("RENAMETIME_HOME")
    d = home if home else os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def config_path():
    return os.path.join(app_dir(), "config.json")


def history_path():
    return os.path.join(app_dir(), "history.json")


BATCH_QUEUE = "batch_queue.txt"
BATCH_LOCK = "batch.lock"
BATCH_QUEUE_LOCK = "batch_queue.lock"


def _queue_path():
    return os.path.join(app_dir(), BATCH_QUEUE)


def _lock_path():
    return os.path.join(app_dir(), BATCH_LOCK)


def _queue_lock_path():
    return os.path.join(app_dir(), BATCH_QUEUE_LOCK)


def _acquire_queue_lock(timeout=5.0):
    """串行化队列文件的「追加」与「取走」。

    队列被几十个进程同时写：资源管理器多选时每个文件各启一个进程，都执行
    queue_paths()。Windows 上文本模式追加（O_APPEND）实际是「定位到末尾再写」，
    不是原子操作，两个进程会定位到同一位置互相覆盖——轻则丢行，重则把某个
    多字节汉字从中间截断，留下非法 UTF-8，导致后续所有进程读队列时解码崩溃。
    """
    lp = _queue_lock_path()
    deadline = time.time() + timeout
    while True:
        try:
            fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, ("%d %s" % (os.getpid(), time.time())).encode("ascii"))
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            holder = _read_lock_pid(lp)
            if holder > 0 and not _pid_alive(holder):
                try:                        # 持有者已退出，残留锁立刻清掉重试
                    os.remove(lp)
                except OSError:
                    pass
                continue
            if time.time() >= deadline:
                try:                        # 兜底：持有者卡死时按文件年龄判定陈旧锁
                    if time.time() - os.path.getmtime(lp) > 3:
                        os.remove(lp)
                        continue
                except OSError:
                    pass
                return False
            time.sleep(0.01)
        except OSError:
            return False


def _release_queue_lock():
    try:
        os.remove(_queue_lock_path())
    except OSError:
        pass


def _decode_queue(raw):
    """把队列原始字节解析成路径列表。

    进程被强杀或并发写入可能留下半截行（多字节汉字被从中间截断）。
    不能因为一行坏数据让整批失败：坏行直接丢弃，其余路径照常处理。
    """
    out = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            s = ln.decode("utf-8").strip()
        except UnicodeDecodeError:
            continue
        if s:
            out.append(s)
    return out


def queue_paths(paths):
    """把本次收到的路径写入批次队列（供主控进程汇总）。"""
    p = _queue_path()
    for _ in range(30):
        if not _acquire_queue_lock():
            time.sleep(0.05)
            continue
        try:
            try:                                # 清理上次异常退出残留的陈旧队列
                if time.time() - os.path.getmtime(p) > 30:
                    os.remove(p)
            except OSError:
                pass
            data = "".join(x + "\n" for x in paths).encode("utf-8")
            with open(p, "ab") as f:
                f.write(data)
                f.flush()
            return True
        except OSError:
            time.sleep(0.05)
        finally:
            _release_queue_lock()
    return False


def read_queue():
    try:
        with open(_queue_path(), "rb") as f:
            return _decode_queue(f.read())
    except OSError:
        return []


def take_queue():
    """原子取走整个队列：把队列文件改名成自己专属的名字再读。

    不能「读完再删」——两个动作之间若有进程投递，它的路径会被随后的删除
    一起抹掉，而那个进程已经退出了，队列里的这条路径将永远无人处理，
    对应文件就再也改不了名。改名是原子操作，投递方要么写进旧文件（被我们取走），
    要么写进新建的队列文件（留下一轮继续处理），不会丢失。
    """
    mine = _queue_path() + ".%d" % os.getpid()
    if not _acquire_queue_lock():
        return []                            # 拿不到队列锁就这一轮先不取，交给外层重试
    try:
        os.replace(_queue_path(), mine)      # 同一目录内 rename 是原子的
    except OSError:
        return []
    finally:
        _release_queue_lock()
    try:
        with open(mine, "rb") as f:
            return _decode_queue(f.read())
    except OSError:
        return []
    finally:
        try:
            os.remove(mine)
        except OSError:
            pass


RELAY_QUEUE_DIR = "queue"
RELAY_LOCK = "relay.lock"


def _relay_queue_dir():
    return os.path.join(app_dir(), RELAY_QUEUE_DIR)


def _relay_lock_path():
    return os.path.join(app_dir(), RELAY_LOCK)


def _release_relay_lock():
    try:
        os.remove(_relay_lock_path())
    except OSError:
        pass


def _read_relay_file(p):
    """relay.vbs 投递的单个路径文件（UTF-16 文本）。读不出就返回 None。"""
    try:
        with open(p, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    for enc in ("utf-16", "utf-8"):
        try:
            s = raw.decode(enc).strip()
            if s:
                return s
            return None
        except UnicodeDecodeError:
            continue
    return None


def relay_pending():
    try:
        return os.listdir(_relay_queue_dir())
    except OSError:
        return []


PART_PREFIX = ".part-"


def drain_relay_queue(quiet=0.3, cap=8.0, empty_wait=0.25):
    """收集 relay.vbs 投递的全部路径（等队列不再增长后再一次性取走）。

    资源管理器多选时每个文件各启动一个 relay.vbs（约 50ms 的小脚本），
    它们各自往 queue/ 写一个独立文件后退出；这里等新文件不再出现达
    quiet 秒，说明所有 relay 都已投递完毕，然后全部读出并删除。

    relay.vbs 先写 `.part-*` 临时文件，关闭后再原子改名成最终文件，
    所以这里只把非 `.part-` 文件算作待处理项；偶尔残留的 `.part-` 文件
    超过 30 秒后清理。读不出/空文件保留重试，超时才丢弃，避免把正在
    写入的路径误删。
    """
    qdir = _relay_queue_dir()
    t0 = last_change = time.time()
    last_n = -1
    while True:
        try:
            entries = os.listdir(qdir)
        except OSError:
            entries = []
        now = time.time()
        n = 0
        for x in entries:
            p = os.path.join(qdir, x)
            if not os.path.isfile(p):
                continue
            if x.startswith(PART_PREFIX):
                try:
                    if now - os.path.getmtime(p) > 30:
                        os.remove(p)
                except OSError:
                    pass
                continue
            n += 1
        if n != last_n:
            last_n, last_change = n, now
        if n > 0 and now - last_change >= quiet:
            break
        if n == 0 and now - t0 >= empty_wait:
            break
        if now - t0 >= cap:
            break
        time.sleep(0.03)
    paths = []
    try:
        names = sorted(os.listdir(qdir))
    except OSError:
        names = []
    for name in names:
        p = os.path.join(qdir, name)
        if not os.path.isfile(p) or name.startswith(PART_PREFIX):
            continue
        s = _read_relay_file(p)
        if s:
            paths.append(s)
            try:
                os.remove(p)
            except OSError:
                pass
        else:
            # 读不出（可能仍被写入/损坏）：先留着，陈旧了才丢
            try:
                if time.time() - os.path.getmtime(p) > 10:
                    os.remove(p)
            except OSError:
                pass
    return normalize_paths(paths)


def _pid_alive(pid):
    """判断进程是否还活着。用于识别残留的批次锁。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        except Exception:
            return True             # 查不了就保守当作活着，避免两个主控并发
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_lock_pid(lp):
    try:
        with open(lp, "r", encoding="ascii") as f:
            return int(f.readline().split()[0])
    except (OSError, ValueError, IndexError):
        return -1


def try_become_leader():
    """尝试成为批次主控进程（先到先得）。返回 True 表示本进程负责执行这一批。

    锁文件里写着持有者的 PID。若锁存在但持有者进程已经不在（被强杀、崩溃、
    任务管理器结束），这个锁就是残留的——必须立刻接管，否则后面所有进程都会
    以为「已有主控」而只投递不执行，路径永远躺在队列里没人改。
    """
    lp = _lock_path()
    for _ in range(3):
        try:
            fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, ("%d %s" % (os.getpid(),
                                          datetime.datetime.now().isoformat())).encode("ascii"))
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            holder = _read_lock_pid(lp)
            stale = (holder > 0 and not _pid_alive(holder)) or \
                    (holder <= 0 and time.time() - os.path.getmtime(lp) > 30)
            if not stale:
                return False
            try:                    # 残留锁，清掉后重试抢占
                os.remove(lp)
            except OSError:
                return False
        except OSError:
            return False
    return False


def _sibling_count():
    """统计当前仍在运行的同类进程数（排除自己这一家）。

    打包后的 exe 用它判断“还有进程正在启动”：
      0   → 只剩自己这一家，说明其它进程都已投递完毕，可以立即执行；
      >0  → 还有别的进程在解压启动中，继续等。
    源码运行时无法可靠识别同类进程（都是 python.exe），返回 -1 表示“未知”。

    注意排除“自己这一家”：PyInstaller onefile 会派生一个同名的父进程，
    它与子进程是同一次调用，若计入会导致主控永远等不到 0 而空耗到 cap 上限。
    """
    if not getattr(sys, "frozen", False):
        return -1
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        k32 = ctypes.windll.kernel32
        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = -1
        me = os.getpid()
        target = os.path.basename(sys.executable).lower()
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == INVALID_HANDLE_VALUE:
            return -1
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            entries = []                     # 所有同类进程 (pid, ppid)，先收齐再判定
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if pe.szExeFile.lower() == target:
                        entries.append((int(pe.th32ProcessID),
                                        int(pe.th32ParentProcessID)))
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
            by_pid = dict(entries)

            # 标记「自己这一家」：自己 + 同名父进程 + 同名子进程。
            # 必须先收齐再判定：PID 小的先被枚举，onefile 派生的父进程一定排在
            # 子进程之前，边遍历边判会漏掉父进程、把自己人当成还在启动的别人。
            # 向上只认一层且必须是同类进程——各次调用的父进程都是 explorer.exe，
            # 若无界上溯会把所有兄弟进程都算成自己人，反而永远等不到 0。
            mine = {me}
            parent = by_pid.get(me)
            if parent is not None and parent in by_pid:
                mine.add(parent)
            changed = True
            while changed:                    # 自己派生的子进程（多层保险）
                changed = False
                for pid, ppid in entries:
                    if ppid in mine and pid not in mine:
                        mine.add(pid)
                        changed = True
            return sum(1 for pid, _ppid in entries if pid not in mine)
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return -1


def collect_batch(quiet=0.35, cap=15.0, hold_lock=True):
    """主控进程：等待其它进程投递完毕后取走整批路径。

    资源管理器多选时每个文件各启动一个进程，这里等待“队列不再增长”一段时间，
    收齐全部路径后原子取走队列，返回整批路径。

    结束条件（两者都要满足，缺一不可）：
      1) 队列已静默 quiet 秒；
      2) _sibling_count() <= 0，即没有别的同类进程还在启动。

    为什么两个条件都要：资源管理器是逐个拉起进程的，第一个进程投递完并退出后，
    后面几个可能还没被创建出来，此时队列确实“不再增长”，但批次远未收齐——
    只看静默时间会漏改。只看进程数也不行：子进程退出与新进程创建之间存在空窗。

    hold_lock 为 False 时不释放批次锁，由调用方决定何时放锁——主控必须在整个
    聚合期间持有锁，否则后到的进程投递后会成为「跟随进程」直接退出，
    而此时已无主控在处理它的路径，该文件就被漏掉了。
    """
    t0 = last_change = time.time()
    last_n = -1
    while time.time() - t0 < cap:
        n = len(read_queue())
        now = time.time()
        if n != last_n:
            last_n, last_change = n, now
        elif now - last_change >= quiet and _sibling_count() <= 0:
            break
        time.sleep(0.05)
    paths = take_queue()          # 原子取走：期间新投递的路径会留在新队列里
    if not hold_lock:
        try:
            os.remove(_lock_path())
        except OSError:
            pass
    return normalize_paths(paths)


def log_path():
    return os.path.join(app_dir(), "rename_time.log")


def load_config():
    """读取配置，并把界面语言应用到全局 i18n 状态。"""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    except Exception:
        # 首次运行：用系统语言环境决定初始界面语言
        cfg["language"] = i18n.detect_lang()
    _validate(cfg)
    i18n.set_lang(cfg["language"])
    return cfg


def save_config(cfg):
    _validate(cfg)
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        return True
    except Exception as e:
        print("保存配置失败: %s" % e, file=sys.stderr)
        return False


def _validate(cfg):
    if not cfg.get("date_format"):
        cfg["date_format"] = "%Y%m%d"
    if cfg.get("date_source") not in ("created", "modified", "accessed"):
        cfg["date_source"] = "created"
    if cfg.get("include_time") not in ("none", "hm", "hms"):
        cfg["include_time"] = "none"
    if cfg.get("position") not in ("prefix", "suffix"):
        cfg["position"] = "prefix"
    if cfg.get("existing_date") not in ("skip", "replace", "add"):
        cfg["existing_date"] = "skip"
    if cfg.get("conflict") not in ("suffix", "skip"):
        cfg["conflict"] = "suffix"
    if cfg.get("scope") not in ("both", "files", "folders"):
        cfg["scope"] = "both"
    if not i18n.is_supported(cfg.get("language", "")):
        cfg["language"] = i18n.DEFAULT_LANG
    if cfg.get("verb_text") is None:
        cfg["verb_text"] = ""
    cfg["hotkey"] = hk.normalize_hotkey(cfg.get("hotkey"))
    cfg["hotkey_enabled"] = bool(cfg.get("hotkey_enabled"))
    try:
        cfg["seq_digits"] = max(1, min(6, int(cfg.get("seq_digits", 3))))
    except Exception:
        cfg["seq_digits"] = 3


def parse_exclude_exts(text):
    if not text:
        return set()
    parts = re.split(r"[,;，；\s]+", text)
    out = set()
    for p in parts:
        p = p.strip().lower()
        if not p:
            continue
        if not p.startswith("."):
            p = "." + p
        out.add(p)
    return out


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def long_path(p):
    """Windows 长路径（>260 字符）支持。"""
    p = os.path.abspath(p)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC" + p[1:]
    return "\\\\?\\" + p


FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4


def is_hidden_or_system(path):
    try:
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == 0xFFFFFFFF:
            return False
        return bool(attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))
    except Exception:
        return False


def split_arg(a):
    """把一个命令行参数拆成一个或多个路径。

    兼容 Explorer 各种传参方式：
      * 每个文件一个参数（C:\\a.txt）
      * 多个带引号路径挤在一个参数里（"C:\\a b.txt" "C:\\c d.txt"）
      * 双层引号（""C:\\a.txt""，%1 被 shell 预先加引号时会出现）
    （Windows 文件名不允许包含引号，因此该拆分是安全的。）
    """
    a = a.strip()
    if not a:
        return []
    if '"' not in a:
        return [a]
    # 反复剥掉成对的首尾引号（处理 ""C:\path"" 这类双层引号）
    while len(a) > 1 and a.startswith('"') and a.endswith('"'):
        inner = a[1:-1]
        if '"' in inner:
            break
        a = inner.strip()
    if not a:
        return []
    if '"' not in a:
        return [a]
    lex = shlex.shlex(a, posix=False)
    lex.whitespace_split = True
    try:
        toks = list(lex)
    except ValueError:
        toks = [a]
    out = []
    for t in toks:
        t = t.strip()
        if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
            t = t[1:-1]
        if t:
            out.append(t)
    return out


def normalize_paths(args):
    paths = []
    for a in args:
        paths.extend(split_arg(a))
    # 去重保序
    seen, out = set(), []
    for p in paths:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def write_log(lines):
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write("[%s]\n" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            for ln in lines:
                f.write("  %s\n" % ln)
    except Exception:
        pass


def append_launch_log(msg):
    """启动/调用日志：windowed 模式下没有控制台，出问题时靠它排查。"""
    try:
        p = os.path.join(app_dir(), "launch.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write(msg.rstrip() + "\n")
        # 只保留最近 300 行，避免无限增长
        try:
            with open(p, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) > 300:
                with open(p, "w", encoding="utf-8") as f:
                    f.writelines(lines[-300:])
        except Exception:
            pass
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 重命名引擎
# ---------------------------------------------------------------------------

# 匹配文件名开头已有的“日期Token”（用于 跳过/替换 逻辑）
_DATE_TOKEN_RE = re.compile(
    r"^\s*(?:"
    r"\d{4}[-_.]?\d{1,2}[-_.]?\d{1,2}(?:[T _\-]\d{2}[-.:]?\d{2}(?:[-.:]?\d{2})?)?"  # 2015-10-10 / 20151010 / 2015-10-10 14-30
    r"|\d{8}(?:\d{2}){0,3}"                                                          # 20151010 / 20151010143005
    r"|\d{2,4}[-_.]\d{1,2}[-_.]\d{1,2}"                                              # 15-10-10 / 2015.10.10
    r"|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"                                      # 2015年10月10日
    r")"
)
_LEAD_SEP_RE = re.compile(r"^[\s_\-\.。，,、:：]+")


def leading_date_token(name):
    m = _DATE_TOKEN_RE.match(name)
    return m.group(0).strip() if m else None


def strip_leading_date(base):
    """去掉开头的日期Token，返回 (剩余名字, Token)。剩余为空则原样返回。"""
    m = _DATE_TOKEN_RE.match(base)
    if not m:
        return base, None
    token = m.group(0).strip()
    rest = _LEAD_SEP_RE.sub("", base[m.end():])
    return (rest if rest.strip() else base), token


def file_datetime(path, cfg):
    st = os.stat(long_path(path))
    src = cfg.get("date_source", "created")
    if src == "modified":
        ts = st.st_mtime
    elif src == "accessed":
        ts = st.st_atime
    else:
        ts = st.st_ctime          # Windows 上为创建时间
    return datetime.datetime.fromtimestamp(ts)


def build_stamp(dt, cfg):
    """按配置把日期(可选时间)格式化成字符串。"""
    date_str = dt.strftime(cfg.get("date_format", "%Y%m%d"))
    mode = cfg.get("include_time", "none")
    if mode == "hm":
        return date_str + cfg.get("time_sep", "_") + dt.strftime("%H%M")
    if mode == "hms":
        return date_str + cfg.get("time_sep", "_") + dt.strftime("%H-%M-%S")
    return date_str


def sample_new_name(cfg, name="某某文件.pdf", is_dir=False):
    """设置界面里的效果示例。"""
    root, ext = (name, "") if is_dir else os.path.splitext(name)
    stamp = build_stamp(SAMPLE_DT, cfg)
    sep = cfg.get("separator", " ")
    if cfg.get("position") == "prefix":
        new_base = stamp + sep + root if sep else stamp + root
    else:
        new_base = root + sep + stamp if sep else root + stamp
    return new_base + ext


def collect_targets(paths, cfg):
    """把传入路径展开为待处理条目列表（含跳过原因）。"""
    scope = cfg.get("scope", "both")
    include_hidden = bool(cfg.get("include_hidden"))

    def allowed(is_dir):
        if scope == "files" and is_dir:
            return False
        if scope == "folders" and not is_dir:
            return False
        return True

    items, seen = [], set()

    def add(p):
        p = os.path.abspath(p)
        key = os.path.normcase(p)
        if key in seen:
            return
        seen.add(key)
        exists = os.path.exists(p)
        is_dir = os.path.isdir(p) if exists else False
        reason_key = None
        if not exists:
            reason_key = "reason.not_exist"
        elif not allowed(is_dir):
            reason_key = "reason.type_scope"
        elif is_hidden_or_system(p) and not include_hidden:
            reason_key = "reason.hidden"
        items.append({"path": p, "is_dir": is_dir, "skip": reason_key})

    for p in paths:
        p0 = os.path.abspath(p)
        if os.path.isdir(p0) and cfg.get("recursive"):
            # 先收集所有文件，再按“自底向上”收集文件夹，最后处理文件夹自身
            dirs = []
            for root, dnames, fnames in os.walk(p0):
                for f in fnames:
                    add(os.path.join(root, f))
                for d in dnames:
                    dirs.append(os.path.join(root, d))
                dirs.append(root)
            for d in sorted(set(dirs), key=lambda x: x.count(os.sep), reverse=True):
                add(d)
            add(p0)
        else:
            add(p0)
    return items


def skip_plan(path, is_dir, name, reason_key, reason_args=()):
    """构造一条“跳过”计划。reason_key 用于按界面语言显示，reason 保留日志用的中文。"""
    return dict(path=path, new_path="", is_dir=is_dir, old_name=name, new_name="",
                status="skip", reason_key=reason_key, reason_args=tuple(reason_args),
                reason=i18n.tr(reason_key, *reason_args), checked=False)


def build_plans(items, cfg):
    """生成重命名计划。每个计划: path/new_path/is_dir/old_name/new_name/status/reason_key"""
    exclude_exts = parse_exclude_exts(cfg.get("exclude_exts", ""))
    plans = []
    seq = 0

    for it in items:
        path, is_dir = it["path"], it["is_dir"]
        name = os.path.basename(path.rstrip("\\/")) or path

        if it["skip"]:
            plans.append(skip_plan(path, is_dir, name, it["skip"]))
            continue

        root, ext = (name, "") if is_dir else os.path.splitext(name)
        if ext.lower() in exclude_exts:
            plans.append(skip_plan(path, is_dir, name, "reason.ext_excluded"))
            continue

        existing = leading_date_token(name)
        if existing and cfg.get("existing_date") == "skip":
            plans.append(skip_plan(path, is_dir, name, "reason.has_date"))
            continue

        try:
            dt = file_datetime(path, cfg)
        except OSError as e:
            plans.append(skip_plan(path, is_dir, name, "reason.read_fail", (str(e),)))
            continue

        base = root
        if existing and cfg.get("existing_date") == "replace":
            base, _tok = strip_leading_date(root)

        stamp = build_stamp(dt, cfg)
        seq_str = ""
        if cfg.get("sequence"):
            seq += 1
            seq_str = cfg.get("seq_sep", "_") + str(seq).zfill(int(cfg.get("seq_digits", 3)))

        sep = cfg.get("separator", " ")
        if cfg.get("position") == "prefix":
            new_base = stamp + seq_str + sep + base if sep else stamp + seq_str + base
        else:
            new_base = base + sep + stamp + seq_str if sep else base + stamp + seq_str

        new_name = new_base + ext
        if new_name == name:
            plans.append(skip_plan(path, is_dir, name, "reason.same_name"))
            continue

        parent = os.path.dirname(path)
        new_path = os.path.join(parent, new_name)
        if os.path.exists(new_path) and os.path.normcase(new_path) != os.path.normcase(path):
            if cfg.get("conflict") == "skip":
                plans.append(skip_plan(path, is_dir, name, "reason.target_exists"))
                continue
            i = 1
            while i <= 999:
                cand_name = "%s (%d)%s" % (new_base, i, ext)
                cand_path = os.path.join(parent, cand_name)
                if not os.path.exists(cand_path):
                    new_name, new_path = cand_name, cand_path
                    break
                i += 1
            else:
                plans.append(dict(path=path, new_path="", is_dir=is_dir,
                                  old_name=name, new_name="", status="skip",
                                  reason="冲突项过多，跳过", checked=False))
                continue

        plans.append(dict(path=path, new_path=new_path, is_dir=is_dir,
                          old_name=name, new_name=new_name, status="ok",
                          reason="", checked=True))
    return plans


def execute_plans(plans, cfg, use_check=True):
    """执行计划。返回统计与结果列表；成功的批次写入撤销历史。"""
    ok = skip = err = 0
    done_items = []
    results = []
    for pl in plans:
        if pl["status"] != "ok" or (use_check and not pl.get("checked", True)):
            pl["status"] = pl["status"] if pl["status"] != "ok" else "skip"
            if not pl.get("reason"):
                pl["reason_key"] = "reason.uncheck"
                pl["reason"] = i18n.tr("reason.uncheck")
            skip += 1
            results.append(pl)
            continue
        try:
            os.rename(long_path(pl["path"]), long_path(pl["new_path"]))
            pl["status"] = "done"
            ok += 1
            done_items.append({"old": pl["path"], "new": pl["new_path"],
                               "is_dir": pl["is_dir"]})
        except OSError as e:
            pl["status"] = "error"
            pl["reason"] = str(e)
            err += 1
        results.append(pl)

    if done_items:
        if cfg.get("record_history", True):
            History().add_batch(done_items)
        else:
            append_launch_log("  已关闭历史记录，本次 %d 项不入撤销历史" % len(done_items))
        write_log(["成功 %d / 跳过 %d / 失败 %d" % (ok, skip, err)] +
                  ["%s -> %s" % (os.path.basename(d["old"]), os.path.basename(d["new"]))
                   for d in done_items])
    return {"ok": ok, "skip": skip, "error": err, "results": results}


def plan_reason(pl):
    """取计划的显示原因（按当前界面语言）。"""
    key = pl.get("reason_key")
    if key:
        return i18n.tr(key, *pl.get("reason_args", ()))
    return pl.get("reason", "")


# ---------------------------------------------------------------------------
# 撤销历史
# ---------------------------------------------------------------------------

class History(object):
    def __init__(self):
        self.path = history_path()
        self.batches = []
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.batches = data[:MAX_HISTORY]
        except Exception:
            self.batches = []

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.batches[:MAX_HISTORY], f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def add_batch(self, items):
        self.batches.insert(0, {
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "items": items,
        })
        self.batches = self.batches[:MAX_HISTORY]
        self.save()

    def remove(self, index):
        if 0 <= index < len(self.batches):
            del self.batches[index]
            self.save()

    def clear(self):
        """清空全部历史，返回被删除的批次数。"""
        n = len(self.batches)
        self.batches = []
        self.save()
        append_launch_log("  历史已清空：%d 批" % n)
        return n


def undo_batch(batch):
    """按相反顺序还原一个批次，返回 (成功数, 失败数)。"""
    ok = err = 0
    for item in reversed(batch.get("items", [])):
        src, dst = item.get("new", ""), item.get("old", "")
        if not src or not dst:
            err += 1
            continue
        if not os.path.exists(long_path(src)):
            continue                      # 已被还原 / 不存在
        if os.path.exists(long_path(dst)):
            err += 1                      # 原路径被占用
            continue
        try:
            os.rename(long_path(src), long_path(dst))
            ok += 1
        except OSError:
            err += 1
    return ok, err


# ---------------------------------------------------------------------------
# 右键菜单注册（HKCU\Software\Classes，无需管理员）
# ---------------------------------------------------------------------------

def _verb_key_paths():
    base = r"Software\Classes"
    return {
        "files": base + r"\*\shell\\" + VERB_KEY_NAME,
        "dirs": base + r"\Directory\shell\\" + VERB_KEY_NAME,
        "background": base + r"\Directory\Background\shell\\" + VERB_KEY_NAME,
    }


def _set_verb(key_path, text, command, icon=None):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, text)
        # Player：一次传入所有选中项（配合命令行的 "%*"）
        winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
        # 菜单项排在右键菜单最前面，避免与“打开”混淆
        winreg.SetValueEx(key, "Position", 0, winreg.REG_SZ, "Top")
        if icon:
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path + r"\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)


def _reg_delete_tree(root, path):
    import winreg
    try:
        key = winreg.OpenKey(root, path)
    except FileNotFoundError:
        return
    except OSError:
        return
    try:
        while True:
            try:
                sub = winreg.EnumKey(key, 0)
            except OSError:
                break
            _reg_delete_tree(root, path + "\\" + sub)
    finally:
        winreg.CloseKey(key)
    try:
        winreg.DeleteKey(root, path)
    except OSError:
        pass


def relay_script():
    """与当前 exe 同目录的 relay.vbs（没有则返回 None）。"""
    if not getattr(sys, "frozen", False):
        return None
    p = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "relay.vbs")
    return p if os.path.exists(p) else None


def launcher_commands():
    """根据当前运行形态返回 (文件/文件夹菜单命令, 空白处菜单命令)。

    注意：传统静态 verb 只认 %1（第一个参数）；%* 不是有效占位符（会被展开成空串）。
    多选时资源管理器为每个选中项各启动一次命令，所以默认注册到 relay.vbs：
    每个文件只起一个极轻的转发脚本（把路径写进 queue/），真正干活的
    RenameTime.exe --drain 全程只有一个进程（见 drain_relay_queue）。
    没有 relay.vbs 时退回旧方式（每个文件各起一个主程序 + 队列聚合）。
    """
    relay = relay_script()
    if relay:
        return ('wscript.exe //nologo //B "%s" "%%1"' % relay,
                'wscript.exe //nologo //B "%s" "%%V"' % relay)
    if getattr(sys, "frozen", False):
        exe = os.path.abspath(sys.executable)
        return ('"%s" --run "%%1"' % exe, '"%s" --run "%%V"' % exe)
    pyw = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = os.path.abspath(sys.executable)
    script = os.path.abspath(__file__)
    return ('"%s" "%s" --run "%%1"' % (pyw, script),
            '"%s" "%s" --run "%%V"' % (pyw, script))


def icon_path():
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_icon.ico")
    return ico if os.path.exists(ico) else None


def register_context_menu(cfg=None):
    """注册右键菜单。返回 (成功标志, 信息列表)。"""
    cfg = cfg or load_config()
    cmd_files, cmd_bg = launcher_commands()
    icon = icon_path()
    keys = _verb_key_paths()
    verb_text = (cfg.get("verb_text") or "").strip() or default_verb_text()
    msgs = []
    try:
        _set_verb(keys["files"], verb_text, cmd_files, icon)
        msgs.append(i18n.tr("reg.files"))
        _set_verb(keys["dirs"], verb_text, cmd_files, icon)
        msgs.append(i18n.tr("reg.dirs"))
        if cfg.get("register_background"):
            _set_verb(keys["background"], verb_text, cmd_bg, icon)
            msgs.append(i18n.tr("reg.bg"))
        else:
            import winreg
            _reg_delete_tree(winreg.HKEY_CURRENT_USER, keys["background"])
        return True, msgs
    except Exception as e:
        return False, [i18n.tr("reg.fail", str(e))]


def unregister_context_menu():
    """注销右键菜单。返回 (成功标志, 信息列表)。"""
    import winreg
    hkcu = winreg.HKEY_CURRENT_USER
    labels = {"files": "unreg.files", "dirs": "unreg.dirs", "background": "unreg.bg"}
    ok = True
    msgs = []
    for name, path in _verb_key_paths().items():
        try:
            _reg_delete_tree(hkcu, path)
            msgs.append(i18n.tr(labels.get(name, "reg.files")))
        except Exception as e:
            ok = False
            msgs.append(i18n.tr("reg.fail", str(e)))
    return ok, msgs


def registration_status():
    import winreg
    out = {}
    for name, path in _verb_key_paths().items():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path):
                out[name] = True
        except OSError:
            out[name] = False
    return out


# ---------------------------------------------------------------------------
# 全局快捷键（后台常驻进程管理）
# ---------------------------------------------------------------------------

HOTKEY_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
HOTKEY_RUN_NAME = "RenameTimeHotkey"


def hotkey_pid_path():
    return os.path.join(app_dir(), "hotkey.pid")


def hotkey_state_path():
    return os.path.join(app_dir(), "hotkey.state")


def hotkey_status():
    """查询快捷键后台常驻状态：{"running": bool, "pid": int, "active": bool}。

    active 表示快捷键当前是否处于注册生效状态：托盘菜单可以只暂停快捷键而
    保留后台进程（托盘图标仍在），此时 running=True 而 active=False。
    """
    pid = hk.read_pid(hotkey_pid_path())
    running = pid > 0 and hk.process_alive(pid)
    active = running
    if running:
        st = hk.read_state(hotkey_state_path())
        if st is not None:
            active = st
    return {"running": running, "pid": pid if running else 0, "active": active}


def hotkey_command_line():
    """写入 HKCU\\...\\Run 的开机自启动命令行。"""
    if getattr(sys, "frozen", False):
        return '"%s" --hotkey' % os.path.abspath(sys.executable)
    pyw = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = os.path.abspath(sys.executable)
    return '"%s" "%s" --hotkey' % (pyw, os.path.abspath(__file__))


def hotkey_autostart_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HOTKEY_RUN_SUBKEY) as k:
            v, _t = winreg.QueryValueEx(k, HOTKEY_RUN_NAME)
            return bool(v)
    except OSError:
        return False


def set_hotkey_autostart(enabled):
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, HOTKEY_RUN_SUBKEY, 0,
                                winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, HOTKEY_RUN_NAME, 0, winreg.REG_SZ,
                                  hotkey_command_line())
            else:
                try:
                    winreg.DeleteValue(k, HOTKEY_RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def _hotkey_spawn_cmd():
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable), "--hotkey"]
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(os.path.abspath(exe)), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return [exe, os.path.abspath(__file__), "--hotkey"]


def _is_our_daemon(pid):
    """尽量确认 pid 确实是我们的后台进程（防止陈旧 pid 文件误判）。"""
    try:
        import ctypes
        import ctypes.wintypes as wt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wt.HANDLE
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                                   ctypes.POINTER(wt.DWORD)]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return True
            base = os.path.basename(buf.value).lower()
            return base in ("renametime.exe", "python.exe", "pythonw.exe", "py.exe")
        finally:
            k32.CloseHandle(h)
    except Exception:
        return True


def start_hotkey_daemon(timeout=5.0):
    """启动全局快捷键后台常驻进程。返回 (ok, detail)。

    detail: running（本来就在跑）/ started / conflict（快捷键被占用）/ failed / timeout
    """
    if hotkey_status()["running"]:
        return True, "running"
    try:
        import subprocess
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        flags = 0x00000008 | 0x00000200 | 0x08000000
        proc = subprocess.Popen(_hotkey_spawn_cmd(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=flags, close_fds=True)
    except Exception as e:
        append_launch_log("  启动快捷键后台失败: %r" % (e,))
        return False, "failed"
    deadline = time.time() + timeout
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            if rc == hk.RC_ALREADY and hotkey_status()["running"]:
                return True, "running"
            if rc == hk.RC_CONFLICT:
                return False, "conflict"
            return False, "failed"
        if hotkey_status()["running"]:
            return True, "started"
        time.sleep(0.05)
    return False, "timeout"


def stop_hotkey_daemon(timeout=2.5):
    """停止快捷键后台常驻进程（通过命名事件通知；超时返回 False）。"""
    pid_path = hotkey_pid_path()
    pid = hk.read_pid(pid_path)
    if pid <= 0 or not hk.process_alive(pid) or not _is_our_daemon(pid):
        for p in (pid_path, hotkey_state_path()):
            try:
                os.remove(p)
            except OSError:
                pass
        return True
    hk.signal_stop()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not hk.process_alive(pid):
            break
        time.sleep(0.03)
    still = hk.process_alive(pid)
    if not still:
        for p in (pid_path, hotkey_state_path()):
            try:
                os.remove(p)
            except OSError:
                pass
    return not still


def apply_hotkey_settings(cfg, old_hotkey=None):
    """按配置同步后台常驻进程与开机自启动，返回 (ok, detail)。

    old_hotkey 为改动前的快捷键：相同且已在运行时不重启进程，只确保开机自启。
    """
    enabled = bool(cfg.get("hotkey_enabled"))
    hotkey = cfg.get("hotkey") or hk.DEFAULT_HOTKEY
    if not enabled:
        stop_hotkey_daemon()
        set_hotkey_autostart(False)
        return True, ""
    st = hotkey_status()
    if st["running"] and st.get("active", True) and old_hotkey == hotkey:
        set_hotkey_autostart(True)
        return True, "running"
    stop_hotkey_daemon()
    ok, detail = start_hotkey_daemon()
    if ok:
        set_hotkey_autostart(True)
        return True, detail
    set_hotkey_autostart(False)
    return False, detail


def pause_hotkey_for_capture():
    """设置界面录制快捷键前暂停后台进程，释放组合键给界面捕获。"""
    st = hotkey_status()
    if st["running"] and st.get("active", True):
        stop_hotkey_daemon()
        return True
    return False


def resume_hotkey_after_capture():
    """录制焦点离开后按已保存配置恢复后台进程。"""
    cfg = load_config()
    if cfg.get("hotkey_enabled") and not hotkey_status()["running"]:
        start_hotkey_daemon()


def _hotkey_rename(paths, cfg):
    plans = build_plans(collect_targets(paths, cfg), cfg)
    return execute_plans(plans, cfg)


TRAY_CMD_OPEN = 1001
TRAY_CMD_TOGGLE = 1002
TRAY_CMD_AUTOSTART = 1003
TRAY_CMD_INFO = 1004
TRAY_CMD_QUIT = 1005


def tray_icon_path():
    """托盘图标文件（源码运行取项目目录，打包后取 _internal 或 exe 同目录）。"""
    candidates = []
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            candidates.append(os.path.join(base, "app_icon.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                                       "app_icon.ico"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_icon.ico"))
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def open_settings_window():
    """从托盘打开设置窗口（新起一个不带参数的进程）。"""
    try:
        import subprocess
        if getattr(sys, "frozen", False):
            cmd = [os.path.abspath(sys.executable)]
        else:
            exe = sys.executable
            pyw = os.path.join(os.path.dirname(os.path.abspath(exe)), "pythonw.exe")
            if os.path.exists(pyw):
                exe = pyw
            cmd = [exe, os.path.abspath(__file__)]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                close_fds=True,
                                creationflags=0x00000008 | 0x00000200)
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(int(proc.pid))
        except Exception:
            pass
        return True
    except Exception as e:
        append_launch_log("  [tray] 打开设置窗口失败: %r" % (e,))
        return False


def _tray_message_box(text, flags=0x40):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags)
    except Exception:
        pass


def _tray_toggle_hotkey(ctl):
    """托盘菜单「启用快捷键」：暂停/恢复注册，并同步配置与开机自启。"""
    cfg = load_config()
    if ctl is not None and ctl.registered:
        ctl.unregister()
        cfg["hotkey_enabled"] = False
        save_config(cfg)
        set_hotkey_autostart(False)
        append_launch_log("  [tray] 快捷键已暂停")
        return False
    if ctl is not None and ctl.register():
        cfg["hotkey_enabled"] = True
        save_config(cfg)
        set_hotkey_autostart(True)
        append_launch_log("  [tray] 快捷键已启用")
        return True
    _tray_message_box(i18n.tr("hk.err.conflict",
                              cfg.get("hotkey") or hk.DEFAULT_HOTKEY), flags=0x30)
    return False


def hotkey_action(cfg):
    """执行一次快捷键动作，返回 (kind, payload)。

    资源管理器聚焦且有选中项（且焦点不在文本输入框）→ 直接重命名；
    其他情况（任意程序输入文字时）→ 在光标处输入当天日期。
    """
    fg, cls, focus_cls = hk.foreground_info()
    if hk.is_explorer_window(cls) and not hk.is_text_focus(focus_cls):
        paths = hk.selected_paths(fg)
        if paths:
            stats = _hotkey_rename(paths, cfg)
            append_launch_log("  [hotkey] 重命名 %d 项：成功 %d / 跳过 %d / 失败 %d" % (
                len(paths), stats["ok"], stats["skip"], stats["error"]))
            return "rename", stats
        append_launch_log("  [hotkey] 资源管理器无选中项，忽略")
        return "none", None
    text = datetime.datetime.now().strftime(cfg.get("date_format") or "%Y%m%d")
    ok = hk.type_text(text)
    append_launch_log("  [hotkey] 输入日期 %r ok=%s" % (text, ok))
    return "text", text


def _hotkey_main():
    """--hotkey：后台常驻，监听全局快捷键，并在右下角通知区域显示托盘图标。

    托盘右键菜单：打开设置 / 启用快捷键（可暂停后保留托盘）/ 开机自启动 /
    显示当前快捷键 / 退出后台。左键单击直接打开设置窗口。
    菜单每次打开都重新读配置，所以界面里的改动立即反映，无需重启后台。
    """
    cfg = load_config()
    hotkey = cfg.get("hotkey") or hk.DEFAULT_HOTKEY
    log = lambda m: append_launch_log("  [hotkey] " + m)

    def trigger():
        try:
            hotkey_action(load_config())
        except Exception:
            import traceback
            append_launch_log("  [hotkey] 处理出错：\n" + traceback.format_exc())

    tray_obj = [None]

    def get_menu():
        cfg2 = load_config()
        tr = i18n.tr
        enabled = bool(cfg2.get("hotkey_enabled"))
        auto = hotkey_autostart_enabled()
        hk_text = cfg2.get("hotkey") or hotkey
        tip = tr("tray.tip", hk_text) if enabled else tr("tray.tip.paused", hk_text)
        items = [
            (TRAY_CMD_OPEN, tr("tray.open"), None, True),
            None,
            (TRAY_CMD_TOGGLE, tr("tray.toggle"), enabled, True),
            (TRAY_CMD_AUTOSTART, tr("tray.autostart"), auto, True),
            (TRAY_CMD_INFO, tr("tray.hotkey", hk_text), None, False),
            None,
            (TRAY_CMD_QUIT, tr("tray.quit"), None, True),
        ]
        return tip, items

    def on_command(cmd):
        ctl = getattr(tray_obj[0], "control", None)
        try:
            if cmd == TRAY_CMD_OPEN:
                open_settings_window()
            elif cmd == TRAY_CMD_TOGGLE:
                _tray_toggle_hotkey(ctl)
            elif cmd == TRAY_CMD_AUTOSTART:
                new = not hotkey_autostart_enabled()
                set_hotkey_autostart(new)
                log("托盘：开机自启动 %s" % ("开启" if new else "关闭"))
            elif cmd == TRAY_CMD_QUIT:
                cfg2 = load_config()
                cfg2["hotkey_enabled"] = False
                save_config(cfg2)
                set_hotkey_autostart(False)
                log("托盘：退出后台")
                if ctl is not None:
                    ctl.quit()
        finally:
            hk.trim_working_set()

    def on_activate():
        open_settings_window()
        hk.trim_working_set()

    tray = tray_ui.TrayIcon(tray_icon_path(), get_menu, on_command, on_activate, log=log)
    tray_obj[0] = tray
    return hk.run_loop(hotkey, trigger, pid_path=hotkey_pid_path(),
                       log=log, tray=tray, state_path=hotkey_state_path())


# ---------------------------------------------------------------------------
# GUI（wxPython）
# ---------------------------------------------------------------------------

wx = None
_GUI_TRIED = False
_GUI_NAMES = frozenset(('_GREY', '_Page', 'BasicPage', 'AdvancedPage', 'MenuPage', 'HotkeyPage', 'UndoPage', 'AboutPage', 'SettingsFrame', '_FilesDropTarget', 'PreviewFrame', 'ResultDialog'))


def _ensure_gui():
    """按需导入 wxPython 并定义界面类。

    右键直接改名（direct_mode 且不显示结果窗口）时完全不需要加载 wx，
    把 wx 的导入推迟到这里，可以让 --drain 快速退出。
    """
    global wx, _GUI_TRIED, _GREY, _Page, BasicPage, AdvancedPage, MenuPage, HotkeyPage, UndoPage, AboutPage, SettingsFrame, _FilesDropTarget, PreviewFrame, ResultDialog
    if _GUI_TRIED:
        return
    _GUI_TRIED = True
    try:
        import wx
    except Exception:  # 无 GUI 环境时仅提供命令行能力
        wx = None
        return

    _GREY = (0x60, 0x60, 0x60)

    class _Page(wx.Panel):
        """设置页基类：收集控件值 / 回填控件值。"""

        def load(self, cfg):
            raise NotImplementedError

        def collect(self, cfg):
            raise NotImplementedError

    # ----------------------------- 基本设置页 -----------------------------

    class BasicPage(_Page):
        def __init__(self, parent):
            super().__init__(parent)
            self.ctl = {}
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)

            # 日期来源
            sb = wx.StaticBox(self, label=tr("basic.source"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.ctl["date_source"] = {}
            for val, key in (("created", "src.created"), ("modified", "src.modified"),
                             ("accessed", "src.accessed")):
                rb = wx.RadioButton(sb, label=tr(key),
                                    style=wx.RB_GROUP if val == "created" else 0)
                self.ctl["date_source"][val] = rb
                row.Add(rb, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 16)
            sbs.Add(row, 0, wx.EXPAND | wx.ALL, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            # 日期格式
            sb = wx.StaticBox(self, label=tr("basic.format"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["date_format"] = wx.ComboBox(sb, value="%Y%m%d")
            self.ctl["date_format"].Bind(wx.EVT_COMBOBOX, self.on_preset)
            sbs.Add(self.ctl["date_format"], 0, wx.EXPAND | wx.ALL, 6)
            hint = wx.StaticText(sb, label=tr("basic.format.hint"))
            hint.SetForegroundColour(wx.Colour(*_GREY))
            sbs.Add(hint, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            # 时间
            sb = wx.StaticBox(self, label=tr("basic.time"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.ctl["include_time"] = {}
            for val, key in (("none", "time.none"), ("hm", "time.hm"), ("hms", "time.hms")):
                rb = wx.RadioButton(sb, label=tr(key),
                                    style=wx.RB_GROUP if val == "none" else 0)
                self.ctl["include_time"][val] = rb
                row.Add(rb, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 16)
            row.Add(wx.StaticText(sb, label=tr("basic.timesep")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["time_sep"] = wx.TextCtrl(sb, size=(40, -1))
            row.Add(self.ctl["time_sep"], 0, wx.ALIGN_CENTER_VERTICAL)
            sbs.Add(row, 0, wx.EXPAND | wx.ALL, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            # 分隔符与位置
            sb = wx.StaticBox(self, label=tr("basic.combine"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(wx.StaticText(sb, label=tr("basic.sep")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["separator"] = wx.ComboBox(sb, value=" ",
                                                choices=[" ", "_", "-", ".", ""])
            self.ctl["separator"].SetMinSize((60, -1))
            row.Add(self.ctl["separator"], 0, wx.RIGHT, 24)
            row.Add(wx.StaticText(sb, label=tr("basic.pos")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["position"] = {}
            for val, key in (("prefix", "pos.prefix"), ("suffix", "pos.suffix")):
                rb = wx.RadioButton(sb, label=tr(key),
                                    style=wx.RB_GROUP if val == "prefix" else 0)
                self.ctl["position"][val] = rb
                row.Add(rb, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
            sbs.Add(row, 0, wx.EXPAND | wx.ALL, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            # 运行方式
            sb = wx.StaticBox(self, label=tr("basic.runmode"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["direct_mode"] = wx.CheckBox(sb, label=tr("basic.direct"))
            self.ctl["show_result"] = wx.CheckBox(sb, label=tr("basic.showresult"))
            sbs.Add(self.ctl["direct_mode"], 0, wx.ALL, 4)
            sbs.Add(self.ctl["show_result"], 0, wx.ALL, 4)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            # 示例
            sb = wx.StaticBox(self, label=tr("basic.sample"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.sample_file = wx.StaticText(sb, label="")
            self.sample_dir = wx.StaticText(sb, label="")
            font = wx.Font(11, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
            self.sample_file.SetFont(font)
            self.sample_dir.SetFont(font)
            self.sample_file.SetForegroundColour(wx.Colour(0x1F, 0x5F, 0xB0))
            self.sample_dir.SetForegroundColour(wx.Colour(0x1F, 0x5F, 0xB0))
            sbs.Add(self.sample_file, 0, wx.ALL, 6)
            sbs.Add(self.sample_dir, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            self.SetSizer(box)
            self._sync_preset_choices()

        def _sync_preset_choices(self):
            """下拉框里显示当前语言下的示例文件名（切换语言后需重建）。"""
            cb = self.ctl["date_format"]
            cur = cb.GetValue()
            cb.Set(format_preset_choices())
            cb.SetValue(cur)

        def on_preset(self, event):
            """选择预设时，同步设置日期格式/时间/连接符。"""
            choices = format_preset_choices()
            label = self.ctl["date_format"].GetValue()
            if label in choices:
                idx = choices.index(label)
                fmt, tmode, tsep = FORMAT_PRESETS[idx]
                self.ctl["date_format"].SetValue(fmt)
                self.ctl["include_time"].get(
                    tmode, self.ctl["include_time"]["none"]).SetValue(True)
                self.ctl["time_sep"].SetValue(tsep)
            self.refresh_sample()
            event.Skip()

        def load(self, cfg):
            for val, rb in self.ctl["date_source"].items():
                rb.SetValue(cfg.get("date_source") == val)
            self.ctl["date_format"].SetValue(cfg.get("date_format", "%Y%m%d"))
            for val, rb in self.ctl["include_time"].items():
                rb.SetValue(cfg.get("include_time") == val)
            self.ctl["time_sep"].SetValue(cfg.get("time_sep", "_"))
            self.ctl["separator"].SetValue(cfg.get("separator", " "))
            for val, rb in self.ctl["position"].items():
                rb.SetValue(cfg.get("position") == val)
            self.ctl["direct_mode"].SetValue(bool(cfg.get("direct_mode")))
            self.ctl["show_result"].SetValue(bool(cfg.get("show_result")))

        def collect(self, cfg):
            for val, rb in self.ctl["date_source"].items():
                if rb.GetValue():
                    cfg["date_source"] = val
            cfg["date_format"] = self.ctl["date_format"].GetValue().strip() or "%Y%m%d"
            for val, rb in self.ctl["include_time"].items():
                if rb.GetValue():
                    cfg["include_time"] = val
            cfg["time_sep"] = self.ctl["time_sep"].GetValue()
            cfg["separator"] = self.ctl["separator"].GetValue()
            for val, rb in self.ctl["position"].items():
                if rb.GetValue():
                    cfg["position"] = val
            cfg["direct_mode"] = self.ctl["direct_mode"].GetValue()
            cfg["show_result"] = self.ctl["show_result"].GetValue()

        def refresh_sample(self):
            cfg = dict(load_config())
            self.collect(cfg)
            self.sample_file.SetLabel(i18n.tr(
                "basic.sample.file", sample_file_name(), sample_new_name(cfg)))
            self.sample_dir.SetLabel(i18n.tr(
                "basic.sample.dir", sample_dir_name(),
                sample_new_name(cfg, sample_dir_name(), True)))

    # ----------------------------- 高级设置页 -----------------------------

    class AdvancedPage(_Page):
        def __init__(self, parent):
            super().__init__(parent)
            self.ctl = {}
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)

            sb = wx.StaticBox(self, label=tr("adv.existing"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["existing_date"] = {}
            for i, (val, key) in enumerate((
                    ("skip", "ex.skip"), ("replace", "ex.replace"), ("add", "ex.add"))):
                rb = wx.RadioButton(sb, label=tr(key), style=wx.RB_GROUP if i == 0 else 0)
                self.ctl["existing_date"][val] = rb
                sbs.Add(rb, 0, wx.ALL, 4)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            sb = wx.StaticBox(self, label=tr("adv.conflict"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["conflict"] = {}
            for i, (val, key) in enumerate((("suffix", "cf.suffix"), ("skip", "cf.skip"))):
                rb = wx.RadioButton(sb, label=tr(key), style=wx.RB_GROUP if i == 0 else 0)
                self.ctl["conflict"][val] = rb
                sbs.Add(rb, 0, wx.ALL, 4)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            sb = wx.StaticBox(self, label=tr("adv.scope"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["scope"] = {}
            for i, (val, key) in enumerate((
                    ("both", "sc.both"), ("files", "sc.files"), ("folders", "sc.folders"))):
                rb = wx.RadioButton(sb, label=tr(key), style=wx.RB_GROUP if i == 0 else 0)
                self.ctl["scope"][val] = rb
                sbs.Add(rb, 0, wx.ALL, 4)
            self.ctl["recursive"] = wx.CheckBox(sb, label=tr("adv.recursive"))
            self.ctl["include_hidden"] = wx.CheckBox(sb, label=tr("adv.hidden"))
            sbs.Add(self.ctl["recursive"], 0, wx.ALL, 4)
            sbs.Add(self.ctl["include_hidden"], 0, wx.ALL, 4)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            sb = wx.StaticBox(self, label=tr("adv.seq"))
            sbs = wx.StaticBoxSizer(sb, wx.HORIZONTAL)
            self.ctl["sequence"] = wx.CheckBox(sb, label=tr("adv.seq.add"))
            sbs.Add(self.ctl["sequence"], 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
            sbs.Add(wx.StaticText(sb, label=tr("adv.seq.digits")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["seq_digits"] = wx.TextCtrl(sb, size=(40, -1))
            sbs.Add(self.ctl["seq_digits"], 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
            sbs.Add(wx.StaticText(sb, label=tr("adv.seq.sep")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["seq_sep"] = wx.TextCtrl(sb, size=(40, -1))
            sbs.Add(self.ctl["seq_sep"], 0, wx.ALIGN_CENTER_VERTICAL)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            sb = wx.StaticBox(self, label=tr("adv.exclude"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["exclude_exts"] = wx.TextCtrl(sb, value="")
            self.ctl["exclude_exts"].SetHint(tr("adv.exclude.hint"))
            sbs.Add(self.ctl["exclude_exts"], 0, wx.EXPAND | wx.ALL, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            self.SetSizer(box)

        def load(self, cfg):
            for val, rb in self.ctl["existing_date"].items():
                rb.SetValue(cfg.get("existing_date") == val)
            for val, rb in self.ctl["conflict"].items():
                rb.SetValue(cfg.get("conflict") == val)
            for val, rb in self.ctl["scope"].items():
                rb.SetValue(cfg.get("scope") == val)
            self.ctl["recursive"].SetValue(bool(cfg.get("recursive")))
            self.ctl["include_hidden"].SetValue(bool(cfg.get("include_hidden")))
            self.ctl["sequence"].SetValue(bool(cfg.get("sequence")))
            self.ctl["seq_digits"].SetValue(str(cfg.get("seq_digits", 3)))
            self.ctl["seq_sep"].SetValue(cfg.get("seq_sep", "_"))
            self.ctl["exclude_exts"].SetValue(cfg.get("exclude_exts", ""))

        def collect(self, cfg):
            for val, rb in self.ctl["existing_date"].items():
                if rb.GetValue():
                    cfg["existing_date"] = val
            for val, rb in self.ctl["conflict"].items():
                if rb.GetValue():
                    cfg["conflict"] = val
            for val, rb in self.ctl["scope"].items():
                if rb.GetValue():
                    cfg["scope"] = val
            cfg["recursive"] = self.ctl["recursive"].GetValue()
            cfg["include_hidden"] = self.ctl["include_hidden"].GetValue()
            cfg["sequence"] = self.ctl["sequence"].GetValue()
            try:
                cfg["seq_digits"] = int(self.ctl["seq_digits"].GetValue())
            except ValueError:
                cfg["seq_digits"] = 3
            cfg["seq_sep"] = self.ctl["seq_sep"].GetValue()
            cfg["exclude_exts"] = self.ctl["exclude_exts"].GetValue().strip()

    # ----------------------------- 右键菜单页 -----------------------------

    class MenuPage(_Page):
        def __init__(self, parent, on_change):
            super().__init__(parent)
            self.on_change = on_change
            self.ctl = {}
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)

            sb = wx.StaticBox(self, label=tr("menu.box"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(wx.StaticText(sb, label=tr("menu.text")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["verb_text"] = wx.TextCtrl(sb, size=(200, -1))
            self.ctl["verb_text"].SetHint(tr("verb.default"))
            row.Add(self.ctl["verb_text"], 1, wx.RIGHT, 12)
            self.ctl["register_background"] = wx.CheckBox(sb, label=tr("menu.bg"))
            row.Add(self.ctl["register_background"], 0, wx.ALIGN_CENTER_VERTICAL)
            sbs.Add(row, 0, wx.EXPAND | wx.ALL, 6)

            row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_register = wx.Button(sb, label=tr("menu.register"))
            self.btn_unregister = wx.Button(sb, label=tr("menu.unregister"))
            self.btn_status = wx.Button(sb, label=tr("menu.status"))
            row.Add(self.btn_register, 0, wx.RIGHT, 8)
            row.Add(self.btn_unregister, 0, wx.RIGHT, 8)
            row.Add(self.btn_status, 0)
            sbs.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

            self.status = wx.StaticText(sb, label="")
            self.status.SetForegroundColour(wx.Colour(*_GREY))
            sbs.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            info = wx.StaticText(self, label=tr("menu.info"))
            info.SetForegroundColour(wx.Colour(*_GREY))
            box.Add(info, 0, wx.EXPAND | wx.ALL, 10)

            self.SetSizer(box)

            self.btn_register.Bind(wx.EVT_BUTTON, self.on_register)
            self.btn_unregister.Bind(wx.EVT_BUTTON, self.on_unregister)
            self.btn_status.Bind(wx.EVT_BUTTON, lambda e: self.refresh_status())

        def load(self, cfg):
            self.ctl["verb_text"].SetValue(cfg.get("verb_text", "") or "")
            self.ctl["register_background"].SetValue(bool(cfg.get("register_background")))
            self.refresh_status()

        def collect(self, cfg):
            # 留空表示跟随界面语言（注册时由 default_verb_text() 决定）
            cfg["verb_text"] = self.ctl["verb_text"].GetValue().strip()
            cfg["register_background"] = self.ctl["register_background"].GetValue()

        def refresh_status(self):
            st = registration_status()
            labels = {"files": "st.files", "dirs": "st.dirs", "background": "st.bg"}
            parts = []
            for k in ("files", "dirs", "background"):
                if st.get(k):
                    parts.append("%s:%s" % (i18n.tr(labels[k]), i18n.tr("st.on")))
                elif k == "background":
                    continue
                else:
                    parts.append("%s:%s" % (i18n.tr(labels[k]), i18n.tr("st.off")))
            self.status.SetLabel(i18n.tr("menu.status.now", "  ".join(parts)))

        def on_register(self, event):
            cfg = dict(load_config())
            self.collect(cfg)
            ok, msgs = register_context_menu(cfg)
            save_config(cfg)
            self.on_change()
            self.refresh_status()
            tail = i18n.tr("menu.reg.ok") if ok else i18n.tr("menu.reg.fail")
            dlg = wx.MessageDialog(
                self, "\n".join(msgs) + "\n\n" + tail, i18n.tr("menu.dlg.reg"),
                wx.OK | (wx.ICON_INFORMATION if ok else wx.ICON_ERROR))
            dlg.ShowModal()
            dlg.Destroy()

        def on_unregister(self, event):
            ok, msgs = unregister_context_menu()
            self.refresh_status()
            dlg = wx.MessageDialog(self, "\n".join(msgs), i18n.tr("menu.dlg.unreg"),
                                   wx.OK | (wx.ICON_INFORMATION if ok else wx.ICON_ERROR))
            dlg.ShowModal()
            dlg.Destroy()

    # ----------------------------- 全局快捷键页 -----------------------------

    class HotkeyPage(_Page):
        def __init__(self, parent):
            super().__init__(parent)
            self.ctl = {}
            self._paused = False
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)

            sb = wx.StaticBox(self, label=tr("hk.box"))
            sbs = wx.StaticBoxSizer(sb, wx.VERTICAL)
            self.ctl["hotkey_enabled"] = wx.CheckBox(sb, label=tr("hk.enable"))
            sbs.Add(self.ctl["hotkey_enabled"], 0, wx.ALL, 6)

            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(wx.StaticText(sb, label=tr("hk.combo")), 0,
                    wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            self.ctl["hotkey"] = wx.TextCtrl(
                sb, value=hk.DEFAULT_HOTKEY, size=(150, -1),
                style=wx.TE_READONLY | wx.TE_CENTER)
            self.ctl["hotkey"].SetToolTip(tr("hk.hint"))
            row.Add(self.ctl["hotkey"], 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            self.btn_reset = wx.Button(sb, label=tr("hk.reset"))
            row.Add(self.btn_reset, 0, wx.ALIGN_CENTER_VERTICAL)
            sbs.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

            hint = wx.StaticText(sb, label=tr("hk.hint"))
            hint.SetForegroundColour(wx.Colour(*_GREY))
            sbs.Add(hint, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

            self.status = wx.StaticText(sb, label="")
            self.status.SetForegroundColour(wx.Colour(*_GREY))
            sbs.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            box.Add(sbs, 0, wx.EXPAND | wx.ALL, 8)

            usage = wx.StaticText(self, label=tr("hk.usage"))
            usage.SetForegroundColour(wx.Colour(*_GREY))
            box.Add(usage, 0, wx.EXPAND | wx.ALL, 10)
            self.SetSizer(box)

            self.ctl["hotkey"].Bind(wx.EVT_KEY_DOWN, self.on_key_down)
            self.ctl["hotkey"].Bind(wx.EVT_SET_FOCUS, self.on_capture_focus)
            self.ctl["hotkey"].Bind(wx.EVT_KILL_FOCUS, self.on_capture_blur)
            self.btn_reset.Bind(wx.EVT_BUTTON, self.on_reset)

        @staticmethod
        def _key_name(keycode):
            if 65 <= keycode <= 90:
                return chr(keycode)
            if 97 <= keycode <= 122:
                return chr(keycode).upper()
            if 48 <= keycode <= 57:
                return chr(keycode)
            if wx.WXK_F1 <= keycode <= wx.WXK_F24:
                return "F%d" % (keycode - wx.WXK_F1 + 1)
            return None

        def apply_captured(self, keycode, ctrl, alt, shift):
            """把捕获到的按键转成规范组合键写入输入框；不合法返回 False。"""
            name = self._key_name(keycode)
            if not name:
                return False
            parts = []
            if ctrl:
                parts.append("Ctrl")
            if alt:
                parts.append("Alt")
            if shift:
                parts.append("Shift")
            parts.append(name)
            try:
                combo = hk.format_hotkey(*hk.parse_hotkey("+".join(parts)))
            except ValueError:
                return False
            self.ctl["hotkey"].SetValue(combo)
            return True

        def on_key_down(self, event):
            self.apply_captured(event.GetKeyCode(), event.ControlDown(),
                                event.AltDown(), event.ShiftDown())

        def on_reset(self, event):
            self.ctl["hotkey"].SetValue(hk.DEFAULT_HOTKEY)

        def on_capture_focus(self, event):
            event.Skip()
            try:
                if pause_hotkey_for_capture():
                    self._paused = True
                    self.status.SetLabel(i18n.tr("hk.status.paused"))
            except Exception:
                pass

        def on_capture_blur(self, event):
            event.Skip()
            try:
                if self._paused:
                    self._paused = False
                    resume_hotkey_after_capture()
                    self.refresh_status()
            except Exception:
                pass

        def refresh_status(self):
            st = hotkey_status()
            if st["running"]:
                if not st.get("active", True):
                    txt = i18n.tr("hk.status.paused.tray", st["pid"])
                elif hotkey_autostart_enabled():
                    txt = i18n.tr("hk.status.run.auto", st["pid"])
                else:
                    txt = i18n.tr("hk.status.run", st["pid"])
            else:
                txt = i18n.tr("hk.status.stop")
            self.status.SetLabel(txt)

        def load(self, cfg):
            self.ctl["hotkey_enabled"].SetValue(bool(cfg.get("hotkey_enabled")))
            self.ctl["hotkey"].SetValue(hk.normalize_hotkey(cfg.get("hotkey")))
            self.refresh_status()

        def collect(self, cfg):
            cfg["hotkey_enabled"] = bool(self.ctl["hotkey_enabled"].GetValue())
            cfg["hotkey"] = hk.normalize_hotkey(self.ctl["hotkey"].GetValue())

    # ----------------------------- 撤销页 -----------------------------

    class UndoPage(_Page):
        def __init__(self, parent):
            super().__init__(parent)
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)
            self.ctl = {}

            # 是否记录历史
            self.ctl["record_history"] = wx.CheckBox(self, label=tr("undo.record"))
            self.ctl["record_history"].Bind(wx.EVT_CHECKBOX, self.on_record_toggle)
            box.Add(self.ctl["record_history"], 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

            self.offline = wx.StaticText(self, label=tr("undo.offline"))
            self.offline.SetForegroundColour(wx.Colour(*_GREY))
            box.Add(self.offline, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

            self.list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
            for i, (key, w) in enumerate(((("undo.col.time"), 180),
                                          (("undo.col.count"), 70),
                                          (("undo.col.desc"), 220))):
                self.list.InsertColumn(i, tr(key), width=w)
            box.Add(self.list, 1, wx.EXPAND | wx.ALL, 8)

            row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_undo = wx.Button(self, label=tr("undo.btn"))
            self.btn_clear = wx.Button(self, label=tr("undo.clear"))
            self.btn_refresh = wx.Button(self, label=tr("undo.refresh"))
            row.Add(self.btn_undo, 0, wx.RIGHT, 8)
            row.Add(self.btn_clear, 0, wx.RIGHT, 8)
            row.Add(self.btn_refresh, 0)
            box.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            hint = wx.StaticText(self, label=tr("undo.hint"))
            hint.SetForegroundColour(wx.Colour(*_GREY))
            box.Add(hint, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
            self.SetSizer(box)

            self.btn_undo.Bind(wx.EVT_BUTTON, self.on_undo)
            self.btn_clear.Bind(wx.EVT_BUTTON, self.on_clear)
            self.btn_refresh.Bind(wx.EVT_BUTTON, lambda e: self.refresh())
            self.refresh()

        def load(self, cfg):
            self.ctl["record_history"].SetValue(bool(cfg.get("record_history", True)))
            self.refresh()

        def collect(self, cfg):
            cfg["record_history"] = self.ctl["record_history"].GetValue()

        def on_record_toggle(self, event):
            cfg = dict(load_config())
            self.collect(cfg)
            save_config(cfg)                      # 立即生效，无需点“保存设置”
            self.refresh()
            event.Skip()

        def refresh(self):
            on = self.ctl["record_history"].GetValue()
            hist = History() if on else None
            n = len(hist.batches) if hist else 0
            self.offline.Show(not on)
            self.list.Show(on)
            self.btn_undo.Enable(n > 0)
            self.btn_clear.Enable(n > 0)
            self.btn_refresh.Enable(on)
            self.list.DeleteAllItems()
            if not on:
                self.Layout()
                return
            for idx, batch in enumerate(hist.batches):
                pos = self.list.InsertItem(self.list.GetItemCount(), batch.get("time", ""))
                self.list.SetItem(pos, 1, str(len(batch.get("items", []))))
                first = batch["items"][0] if batch.get("items") else {}
                desc = ""
                if first:
                    desc = "%s → %s" % (os.path.basename(first.get("old", "")),
                                        os.path.basename(first.get("new", "")))
                self.list.SetItem(pos, 2, desc)
                self.list.SetItemData(pos, idx)

        def on_undo(self, event):
            sel = self.list.GetFirstSelected()
            if sel < 0:
                wx.MessageBox(i18n.tr("undo.select"), i18n.tr("msg.tip"))
                return
            idx = self.list.GetItemData(sel)
            hist = History()
            if not (0 <= idx < len(hist.batches)):
                return
            batch = hist.batches[idx]
            ok, err = undo_batch(batch)
            if err == 0:
                hist.remove(idx)
            self.refresh()
            wx.MessageBox(i18n.tr("undo.done", ok, err), i18n.tr("undo.btn"))

        def on_clear(self, event):
            hist = History()
            if not hist.batches:
                wx.MessageBox(i18n.tr("undo.norecord"), i18n.tr("msg.tip"))
                return
            dlg = wx.MessageDialog(
                self, i18n.tr("undo.clear.ask", len(hist.batches)),
                i18n.tr("undo.clear.title"), wx.YES_NO | wx.ICON_WARNING)
            if dlg.ShowModal() != wx.ID_YES:
                dlg.Destroy()
                return
            dlg.Destroy()
            n = History().clear()
            self.refresh()
            wx.MessageBox(i18n.tr("undo.clear.done", n), i18n.tr("undo.clear.title"))

    # ----------------------------- 关于页 -----------------------------

    class AboutPage(_Page):
        def __init__(self, parent):
            super().__init__(parent)
            tr = i18n.tr
            box = wx.BoxSizer(wx.VERTICAL)
            self.text = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY,
                                    value="")
            box.Add(self.text, 1, wx.EXPAND | wx.ALL, 8)
            self.SetSizer(box)
            self.refresh()

        def refresh(self):
            self.text.SetValue("%s\n\n%s" % (
                i18n.tr("about.version", APP_VERSION), i18n.tr("about.text")))

        def load(self, cfg):
            pass

        def collect(self, cfg):
            pass

    # ----------------------------- 设置主窗口 -----------------------------

    class SettingsFrame(wx.Frame):
        def __init__(self):
            super().__init__(None, title=i18n.tr("title.settings"),
                             size=(800, 720),
                             style=wx.DEFAULT_FRAME_STYLE & ~wx.MAXIMIZE_BOX)
            self.cfg = load_config()
            self.icon = None
            try:
                ico = icon_path()
                if ico and os.path.exists(ico):
                    self.icon = wx.Icon(ico, wx.BITMAP_TYPE_ICO)
                    self.SetIcon(self.icon)
            except Exception:
                pass

            self.lang_codes = [c for c, _n in i18n.LANGUAGES]
            self._build()
            self.Centre()

        # ---- 界面构建（切换语言时整体重建）----

        def _build(self):
            self.SetTitle(i18n.tr("title.settings"))
            panel = wx.Panel(self)
            self.panel = panel
            outer = wx.BoxSizer(wx.VERTICAL)

            row0 = wx.BoxSizer(wx.HORIZONTAL)
            row0.Add(wx.StaticText(panel, label=i18n.tr("basic.language")), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
            self.cb_lang = wx.ComboBox(
                panel, choices=[n for _c, n in i18n.LANGUAGES], style=wx.CB_READONLY)
            self.cb_lang.SetSelection(self.lang_codes.index(i18n.get_lang()))
            row0.Add(self.cb_lang, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
            lang_hint = wx.StaticText(panel, label=i18n.tr("basic.language.hint"))
            lang_hint.SetForegroundColour(wx.Colour(*_GREY))
            row0.Add(lang_hint, 0, wx.ALIGN_CENTER_VERTICAL)
            outer.Add(row0, 0, wx.EXPAND | wx.ALL, 10)

            self.nb = wx.Notebook(panel)
            self.page_basic = BasicPage(self.nb)
            self.page_adv = AdvancedPage(self.nb)
            self.page_menu = MenuPage(self.nb, self.on_menu_change)
            self.page_hotkey = HotkeyPage(self.nb)
            self.page_undo = UndoPage(self.nb)
            self.page_about = AboutPage(self.nb)
            self.nb.AddPage(self.page_basic, i18n.tr("tab.basic"))
            self.nb.AddPage(self.page_adv, i18n.tr("tab.advanced"))
            self.nb.AddPage(self.page_menu, i18n.tr("tab.menu"))
            self.nb.AddPage(self.page_hotkey, i18n.tr("tab.hotkey"))
            self.nb.AddPage(self.page_undo, i18n.tr("tab.undo"))
            self.nb.AddPage(self.page_about, i18n.tr("tab.about"))
            outer.Add(self.nb, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

            row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_save = wx.Button(panel, label=i18n.tr("btn.save"))
            self.btn_default = wx.Button(panel, label=i18n.tr("btn.default"))
            self.btn_close = wx.Button(panel, label=i18n.tr("btn.close"))
            row.Add(self.btn_save, 0, wx.RIGHT, 8)
            row.Add(self.btn_default, 0, wx.RIGHT, 8)
            row.AddStretchSpacer()
            row.Add(self.btn_close, 0)
            outer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
            panel.SetSizer(outer)

            self.cb_lang.Bind(wx.EVT_COMBOBOX, self.on_language_changed)
            self.btn_save.Bind(wx.EVT_BUTTON, self.on_save)
            self.btn_default.Bind(wx.EVT_BUTTON, self.on_default)
            self.btn_close.Bind(wx.EVT_BUTTON, lambda e: self.Close())
            self.Bind(wx.EVT_CLOSE, self.on_close)

            # 任何控件变化都刷新示例
            self._bind_change(self.page_basic)
            self._bind_change(self.page_adv)

            # 支持把文件拖到窗口
            self.SetDropTarget(_FilesDropTarget(self))
            for page in (self.page_basic, self.page_adv, self.page_menu,
                         self.page_hotkey, self.page_undo, self.page_about):
                page.SetDropTarget(_FilesDropTarget(self))

            self.load_pages(self.cfg)

        def _bind_change(self, page):
            """页面内任何控件变化都刷新效果示例。"""
            def refresh(e):
                self.page_basic.refresh_sample()
                e.Skip()

            def walk(win):
                for child in win.GetChildren():
                    yield child
                    for sub in walk(child):
                        yield sub

            for child in walk(page):
                for evt in (wx.EVT_TEXT, wx.EVT_COMBOBOX,
                            wx.EVT_RADIOBUTTON, wx.EVT_CHECKBOX):
                    child.Bind(evt, refresh)

        def on_language_changed(self, event):
            idx = self.cb_lang.GetSelection()
            if idx < 0:
                return
            code = self.lang_codes[idx]
            if code == i18n.get_lang():
                return
            self.cfg = self.collect()
            self.cfg["language"] = code
            i18n.set_lang(code)
            save_config(self.cfg)
            self._rebuild()
            event.Skip()

        def _rebuild(self):
            """按新语言重建整个界面。"""
            old_panel = self.panel
            old_nb = self.nb
            sel = old_nb.GetSelection()
            self._build()
            try:
                self.nb.SetSelection(sel)
            except Exception:
                pass
            old_nb.Destroy()
            old_panel.Destroy()
            self.Layout()

        def load_pages(self, cfg):
            for page in (self.page_basic, self.page_adv, self.page_menu,
                         self.page_hotkey, self.page_undo, self.page_about):
                page.load(cfg)
            self.page_basic.refresh_sample()

        def collect(self):
            cfg = dict(self.cfg)
            cfg["language"] = i18n.get_lang()
            for page in (self.page_basic, self.page_adv, self.page_menu,
                         self.page_hotkey, self.page_undo, self.page_about):
                page.collect(cfg)
            _validate(cfg)
            return cfg

        def on_save(self, event):
            old = dict(self.cfg)
            self.cfg = self.collect()
            save_config(self.cfg)
            self.page_basic.refresh_sample()
            msg = i18n.tr("msg.saved")
            if old.get("hotkey_enabled") or self.cfg.get("hotkey_enabled"):
                ok, detail = apply_hotkey_settings(self.cfg, old.get("hotkey"))
                self.page_hotkey.refresh_status()
                if not ok:
                    msg += "\n\n" + (
                        i18n.tr("hk.err.conflict", self.cfg.get("hotkey"))
                        if detail == "conflict" else i18n.tr("hk.err.fail"))
            wx.MessageBox(msg, i18n.tr("msg.tip"))

        def on_default(self, event):
            prev = dict(self.cfg)
            self.cfg = dict(DEFAULT_CONFIG)
            self.cfg["language"] = i18n.get_lang()
            i18n.set_lang(self.cfg["language"])
            self.load_pages(self.cfg)
            self.page_basic.refresh_sample()
            save_config(self.cfg)
            if prev.get("hotkey_enabled"):
                apply_hotkey_settings(self.cfg, prev.get("hotkey"))
                self.page_hotkey.refresh_status()

        def on_menu_change(self):
            self.cfg = self.collect()
            save_config(self.cfg)

        def on_close(self, event):
            old = dict(self.cfg)
            self.cfg = self.collect()
            save_config(self.cfg)
            if old.get("hotkey_enabled") or self.cfg.get("hotkey_enabled"):
                apply_hotkey_settings(self.cfg, old.get("hotkey"))
            event.Skip()

        def open_preview(self, paths):
            paths = normalize_paths(paths)
            if not paths:
                return
            cfg = self.collect()
            save_config(cfg)
            frame = PreviewFrame(paths, cfg, parent=self)
            frame.Show()

    class _FilesDropTarget(wx.FileDropTarget):
        def __init__(self, frame):
            super().__init__()
            self.frame = frame

        def OnDropFiles(self, x, y, filenames):
            self.frame.open_preview(filenames)
            return True

    # ----------------------------- 预览窗口 -----------------------------

    class PreviewFrame(wx.Frame):
        def __init__(self, paths, cfg, parent=None):
            tr = i18n.tr
            super().__init__(parent, title=tr("title.preview"),
                             size=(880, 520),
                             style=wx.DEFAULT_FRAME_STYLE & ~wx.MAXIMIZE_BOX)
            try:
                ico = icon_path()
                if ico and os.path.exists(ico):
                    self.SetIcon(wx.Icon(ico, wx.BITMAP_TYPE_ICO))
            except Exception:
                pass

            self.cfg = cfg
            self.plans = build_plans(collect_targets(paths, cfg), cfg)

            panel = wx.Panel(self)
            outer = wx.BoxSizer(wx.VERTICAL)

            tip = wx.StaticText(panel, label=tr("pv.tip"))
            tip.SetForegroundColour(wx.Colour(*_GREY))
            outer.Add(tip, 0, wx.ALL, 8)

            self.list = wx.ListCtrl(panel, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
            for i, (label, w) in enumerate((("√", 34), (tr("pv.col.old"), 230),
                                            (tr("pv.col.new"), 260), (tr("pv.col.reason"), 220))):
                self.list.InsertColumn(i, label, width=w)
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

            row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_all = wx.Button(panel, label=tr("pv.all"))
            self.btn_none = wx.Button(panel, label=tr("pv.none"))
            self.btn_settings = wx.Button(panel, label=tr("pv.settings"))
            self.btn_exec = wx.Button(panel, label=tr("pv.exec.n", 0))
            self.btn_exec.SetForegroundColour(wx.Colour(0xC0, 0x30, 0x30))
            row.Add(self.btn_all, 0, wx.RIGHT, 8)
            row.Add(self.btn_none, 0, wx.RIGHT, 8)
            row.Add(self.btn_settings, 0, wx.RIGHT, 8)
            row.AddStretchSpacer()
            row.Add(self.btn_exec, 0)
            outer.Add(row, 0, wx.EXPAND | wx.ALL, 10)
            panel.SetSizer(outer)

            self.list.Bind(wx.EVT_LEFT_DOWN, self.on_click)
            self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_activate)
            self.btn_all.Bind(wx.EVT_BUTTON, lambda e: self.set_all(True))
            self.btn_none.Bind(wx.EVT_BUTTON, lambda e: self.set_all(False))
            self.btn_settings.Bind(wx.EVT_BUTTON, self.on_settings)
            self.btn_exec.Bind(wx.EVT_BUTTON, self.on_exec)

            self.refresh_list()
            self.Centre()

        def refresh_list(self):
            self.list.DeleteAllItems()
            for i, pl in enumerate(self.plans):
                mark = "√" if (pl["status"] == "ok" and pl.get("checked")) else ""
                pos = self.list.InsertItem(i, mark)
                self.list.SetItem(pos, 1, pl["old_name"])
                self.list.SetItem(pos, 2, pl["new_name"] or "—")
                reason = plan_reason(pl)
                if pl["status"] == "ok" and not reason:
                    reason = i18n.tr("pv.pending")
                self.list.SetItem(pos, 3, reason)
                if pl["status"] != "ok":
                    self.list.SetItemTextColour(pos, wx.Colour(0x99, 0x99, 0x99))
                self.list.SetItemData(pos, i)
            self._update_exec_label()

        def _update_exec_label(self):
            n = sum(1 for pl in self.plans
                    if pl["status"] == "ok" and pl.get("checked"))
            self.btn_exec.SetLabel(i18n.tr("pv.exec.n", n))

        def _row_at(self, event):
            pos = event.GetPosition()
            item, flags = self.list.HitTest(pos)
            return item if flags & wx.LIST_HITTEST_ONITEM else -1

        def on_click(self, event):
            idx = self._row_at(event)
            if idx >= 0:
                self._toggle(idx)
            event.Skip()

        def on_activate(self, event):
            self._toggle(event.GetIndex())
            event.Skip()

        def _toggle(self, idx):
            data = self.list.GetItemData(idx)
            if 0 <= data < len(self.plans):
                pl = self.plans[data]
                if pl["status"] == "ok":
                    pl["checked"] = not pl.get("checked", True)
                    self.list.SetItem(idx, 0, "√" if pl["checked"] else "")
                    self._update_exec_label()

        def set_all(self, value):
            for i, pl in enumerate(self.plans):
                if pl["status"] == "ok":
                    pl["checked"] = value
            self.refresh_list()

        def on_settings(self, event):
            frame = SettingsFrame()
            frame.Show()

        def on_exec(self, event):
            n = sum(1 for pl in self.plans
                    if pl["status"] == "ok" and pl.get("checked"))
            if n == 0:
                wx.MessageBox(i18n.tr("pv.nothing"), i18n.tr("msg.tip"))
                return
            dlg = wx.MessageDialog(
                self, i18n.tr("pv.confirm", n), i18n.tr("pv.confirm.title"),
                wx.YES_NO | wx.ICON_QUESTION)
            if dlg.ShowModal() != wx.ID_YES:
                dlg.Destroy()
                return
            dlg.Destroy()
            stats = execute_plans(self.plans, self.cfg)
            ResultDialog(self, stats).ShowModal()
            self.refresh_list()

    # ----------------------------- 结果窗口 -----------------------------

    class ResultDialog(wx.Dialog):
        def __init__(self, parent, stats):
            tr = i18n.tr
            super().__init__(parent, title=tr("title.result"),
                             size=(740, 460),
                             style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            try:
                ico = icon_path()
                if ico and os.path.exists(ico):
                    self.SetIcon(wx.Icon(ico, wx.BITMAP_TYPE_ICO))
            except Exception:
                pass
            self.stats = stats

            outer = wx.BoxSizer(wx.VERTICAL)
            summary = wx.StaticText(
                self, label=tr("rs.summary", stats["ok"], stats["skip"], stats["error"]))
            summary.SetFont(wx.Font(11, wx.FONTFAMILY_DEFAULT,
                                    wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
            outer.Add(summary, 0, wx.ALL, 10)

            self.text = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
            lines = []
            for pl in stats["results"]:
                if pl["status"] == "done":
                    lines.append("✓ %s  →  %s" % (pl["old_name"], pl["new_name"]))
                elif pl["status"] == "error":
                    lines.append("✗ %s ：%s" % (pl["old_name"], plan_reason(pl)))
                else:
                    lines.append("⊘ %s ：%s" % (pl["old_name"], plan_reason(pl)))
            self.text.SetValue("\n".join(lines) if lines else tr("rs.none"))
            outer.Add(self.text, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

            row = wx.BoxSizer(wx.HORIZONTAL)
            self.btn_undo = wx.Button(self, label=tr("rs.undo"))
            self.btn_close = wx.Button(self, label=tr("rs.close"), id=wx.ID_CLOSE)
            row.Add(self.btn_undo, 0, wx.RIGHT, 8)
            row.AddStretchSpacer()
            row.Add(self.btn_close, 0)
            outer.Add(row, 0, wx.EXPAND | wx.ALL, 10)
            self.SetSizer(outer)

            self.btn_undo.Bind(wx.EVT_BUTTON, self.on_undo)
            self.btn_close.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_OK))
            self.Centre()

        def on_undo(self, event):
            hist = History()
            if not hist.batches:
                wx.MessageBox(i18n.tr("undo.norecord"), i18n.tr("msg.tip"))
                return
            batch = hist.batches[0]
            ok, err = undo_batch(batch)
            if err == 0:
                hist.remove(0)
            wx.MessageBox(i18n.tr("undo.done", ok, err), i18n.tr("undo.btn"))
            self.EndModal(wx.ID_OK)


def __getattr__(name):
    """兼容测试/旧代码直接访问 rename_time.SettingsFrame 等界面类。"""
    if name in _GUI_NAMES and wx is None:
        _ensure_gui()
    g = globals()
    if name in g:
        return g[name]
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def gui_settings():
    _ensure_gui()
    if wx is None:
        return
    app = wx.App(False)
    SettingsFrame().Show()
    app.MainLoop()


def _run_engine_only(paths, cfg):
    plans = build_plans(collect_targets(paths, cfg), cfg)
    stats = execute_plans(plans, cfg)
    print(i18n.tr("rs.summary", stats["ok"], stats["skip"], stats["error"]))
    return 0


def gui_run(paths):
    """右键菜单/拖拽调用。返回进程退出码。"""
    cfg = load_config()
    paths = normalize_paths(paths)
    append_launch_log("  gui_run：%d 个路径，direct_mode=%s show_result=%s" % (
        len(paths), cfg.get("direct_mode"), cfg.get("show_result")))
    if not paths:
        return 0
    if cfg.get("direct_mode"):
        plans = build_plans(collect_targets(paths, cfg), cfg)
        stats = execute_plans(plans, cfg)
        append_launch_log("  执行结果：成功 %d，跳过 %d，失败 %d" % (
            stats["ok"], stats["skip"], stats["error"]))
        if cfg.get("show_result"):
            _ensure_gui()
            if wx is None:
                print(i18n.tr("rs.summary", stats["ok"], stats["skip"], stats["error"]))
                return 0
            app = wx.App(False)
            ResultDialog(None, stats).ShowModal()
        else:
            print(i18n.tr("rs.summary", stats["ok"], stats["skip"], stats["error"]))
        return 0
    _ensure_gui()
    if wx is None:
        return _run_engine_only(paths, cfg)
    app = wx.App(False)
    PreviewFrame(paths, cfg).Show()
    app.MainLoop()
    return 0


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------

def _setup_console():
    """Windows 下让命令行输出中文不乱码：
    有控制台时按控制台代码页（如中文系统 936）输出；
    无控制台（管道/重定向/GUI 启动）时统一用 UTF-8。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        import io
        cp = ctypes.windll.kernel32.GetConsoleOutputCP()
        if not cp:
            enc = "utf-8"                     # 无控制台
        elif cp == 65001:
            return                            # 控制台已是 UTF-8
        else:
            enc = "cp%d" % cp
            try:
                "测试".encode(enc)
            except Exception:
                enc = "mbcs"
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding=enc,
                                      errors="replace", line_buffering=True)
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding=enc,
                                      errors="replace", line_buffering=True)
    except Exception:
        pass


def notify_no_paths():
    """没有收到任何有效路径时给出明确提示（避免“点了没反应”）。"""
    append_launch_log("  警告：没有收到任何有效路径")
    _ensure_gui()
    if wx is None:
        print(i18n.tr("np.msg"))
        return
    try:
        app = wx.App(False)
        wx.MessageBox(i18n.tr("np.msg"), i18n.tr("np.title"),
                      wx.OK | wx.ICON_WARNING)
    except Exception:
        pass


def _process_paths(paths):
    """对收齐的一批路径执行（直接执行或预览窗口），返回进程退出码。"""
    if not paths:
        notify_no_paths()
        return 0
    return gui_run(paths)


def _wait_become_leader(timeout=15.0):
    """成为批次主控；若另一主控正在收尾，等它释放锁后接管而不是直接退出。

    最后一个 relay 可能在旧主控释放 relay.lock 之前写出路径，又看到锁还在
    而没有另起进程；旧主控在释放 relay.lock 之后会补收一次队列。若 relay 在
    释放之后启动新主控，它可能撞上旧主控还没放开的 batch.lock，此时必须等待
    接管，否则它的路径就会变成无人处理的孤儿。
    """
    deadline = time.time() + timeout
    while True:
        if try_become_leader():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.03)


def _drain_main():
    """--drain：收齐 relay.vbs 投递的全部路径，在同一个进程里处理整批。"""
    if not _wait_become_leader():
        append_launch_log("  --drain：等待主控锁超时，本进程退出")
        return 0
    rc = 0
    released = False
    try:
        paths = drain_relay_queue()
        append_launch_log("  --drain：收齐 %d 个路径: %r" % (len(paths), paths))
        if paths:
            rc = _process_paths(paths)
        # 先放 relay.lock 再补收：此后再来的 relay 会看到无锁并另起新主控；
        # 而在放锁之前写好的路径，全部由下面这一轮补收兜底，不会出现
        # 「relay 看到锁还在没起进程，旧主控却已经收工」的丢路径窗口。
        _release_relay_lock()
        released = True
        for _ in range(3):
            extra = drain_relay_queue(quiet=0.15, cap=1.0, empty_wait=0.03)
            if not extra:
                break
            append_launch_log("  --drain：补处理收尾瞬间挤入的 %d 个路径" % len(extra))
            rc = _process_paths(extra)
    finally:
        if not released:
            _release_relay_lock()
        try:
            os.remove(_lock_path())
        except OSError:
            pass
    return rc


def main(argv=None):
    _setup_console()
    append_launch_log("[%s] 启动 argv=%r" % (
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), list(sys.argv)))
    load_config()                # 读取配置并应用界面语言
    parser = argparse.ArgumentParser(
        prog=APP_NAME, description="Windows 右键菜单文件日期重命名工具")
    parser.add_argument("paths", nargs="*", help="要处理的文件/文件夹路径")
    parser.add_argument("--run", action="store_true", help="按设置执行重命名（右键菜单调用）")
    parser.add_argument("--drain", action="store_true", help="收齐转发队列后执行（右键菜单经 relay.vbs 调用）")
    parser.add_argument("--register", action="store_true", help="注册右键菜单")
    parser.add_argument("--unregister", action="store_true", help="注销右键菜单")
    parser.add_argument("--status", action="store_true", help="查看右键菜单注册状态")
    parser.add_argument("--undo", action="store_true", help="撤销最近一批重命名")
    parser.add_argument("--hotkey", action="store_true", help="后台常驻，监听全局快捷键（内部使用）")
    parser.add_argument("--hotkey-start", action="store_true", help="启用全局快捷键后台常驻并开机自启")
    parser.add_argument("--hotkey-stop", action="store_true", help="停止全局快捷键后台常驻")
    parser.add_argument("--hotkey-status", action="store_true", help="查看全局快捷键后台状态")
    args = parser.parse_args(argv)

    if args.hotkey:
        return _hotkey_main()
    if args.hotkey_start:
        cfg = load_config()
        cfg["hotkey_enabled"] = True
        save_config(cfg)
        ok, detail = apply_hotkey_settings(cfg, None)
        if ok:
            print(i18n.tr("hk.cli.started", cfg.get("hotkey")))
            return 0
        print(i18n.tr("hk.err.conflict", cfg.get("hotkey"))
              if detail == "conflict" else i18n.tr("hk.err.fail"))
        return 1
    if args.hotkey_stop:
        cfg = load_config()
        cfg["hotkey_enabled"] = False
        save_config(cfg)
        ok = stop_hotkey_daemon()
        set_hotkey_autostart(False)
        print(i18n.tr("hk.cli.stopped.ok") if ok else i18n.tr("hk.err.fail"))
        return 0 if ok else 1
    if args.hotkey_status:
        st = hotkey_status()
        cfg = load_config()
        if st["running"]:
            if st.get("active", True):
                print(i18n.tr("hk.cli.running", st["pid"], cfg.get("hotkey")))
            else:
                print(i18n.tr("hk.cli.paused", st["pid"]))
        else:
            print(i18n.tr("hk.cli.stopped"))
        return 0

    if args.register:
        ok, msgs = register_context_menu()
        print("\n".join(msgs))
        return 0 if ok else 1
    if args.unregister:
        ok, msgs = unregister_context_menu()
        print("\n".join(msgs))
        return 0 if ok else 1
    if args.status:
        st = registration_status()
        labels = {"files": "st.files", "dirs": "st.dirs", "background": "st.bg"}
        for k, key in labels.items():
            print("%s: %s" % (i18n.tr(key),
                              i18n.tr("st.on" if st.get(k) else "st.off")))
        return 0
    if args.undo:
        hist = History()
        if not hist.batches:
            print(i18n.tr("undo.norecord"))
            return 0
        batch = hist.batches[0]
        ok, err = undo_batch(batch)
        if err == 0:
            hist.remove(0)
        print(i18n.tr("undo.done", ok, err))
        return 0
    if args.drain:
        return _drain_main()
    if args.run:
        paths = normalize_paths(args.paths)
        append_launch_log("  --run 直接收到 %d 个参数 -> %d 个路径: %r" % (
            len(args.paths), len(paths), paths))
        # 资源管理器多选时会为每个文件各启动一个进程，这里聚合成一批统一处理
        if len(paths) == 1:
            # 兜底：上一批的主控若被强杀/崩溃，队列里会残留无人认领的路径。
            # 本进程若抢到锁就说明没有活着的控，顺便把残留的一并处理掉。
            stale_left = len(read_queue())
            queue_paths(paths)
            if not try_become_leader():
                append_launch_log("  聚合：本进程为跟随进程，已投递队列，退出")
                return 0
            # 全程持有批次锁：中途放锁会让后到进程投递后成为「跟随进程」直接退出，
            # 而此时已无主控处理它的路径，那个文件就被漏掉了。
            # 这里循环接力，直到再取不到新路径为止，保证一个都不漏。
            collected = []
            for _round in range(6):
                got = collect_batch()
                if got:
                    collected.extend(got)
                    continue
                if not read_queue():
                    # 放锁前再等一小段：确认队列空与释放锁之间可能有进程投递，
                    # 它会看到锁还在而当跟随进程退出，路径就永远留在队列里了。
                    time.sleep(0.15)
                    if not read_queue():
                        break
                    continue
                time.sleep(0.05)    # 队列里还有东西（刚被别的进程投递），再收一轮
            try:
                os.remove(_lock_path())   # 确认收齐后才放锁
            except OSError:
                pass
            # 放锁瞬间可能又挤进一个投递者，它会误判「已有主控」而退出。
            # 这里回查一次并重新接管，把这批残留也处理掉。
            for _late in range(3):
                time.sleep(0.1)
                leftover = read_queue()
                if not leftover:
                    break
                if not try_become_leader():
                    break            # 真有别人在处理，交给它
                extra = collect_batch()
                try:
                    os.remove(_lock_path())
                except OSError:
                    pass
                if not extra:
                    break
                collected.extend(extra)
                append_launch_log("  聚合：补处理放锁瞬间挤入的 %d 个路径" % len(extra))
            paths = normalize_paths(collected)
            append_launch_log("  聚合：本进程为批次主控，收齐 %d 个路径（其中 %d 个是上一批残留）: %r" % (
                len(paths), max(0, len(paths) - stale_left), paths))
        return _process_paths(paths)
    if args.paths:
        # 拖到 exe 上：走预览窗口
        return _process_paths(normalize_paths(args.paths))

    # 默认：打开设置界面
    _ensure_gui()
    if wx is None:
        parser.print_help()
        return 1
    gui_settings()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        append_launch_log("未捕获异常：\n" + traceback.format_exc())
        raise
