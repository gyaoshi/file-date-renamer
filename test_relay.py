#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""relay.vbs + RenameTime.exe --drain 的回归测试。

模拟资源管理器多选：每个选中项启动一次 relay.vbs（wscript），
验证所有路径最终都由【同一个】RenameTime 进程处理。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(HERE, "RenameTime", "RenameTime.exe")
if not os.path.exists(EXE):
    EXE = os.path.join(HERE, "RenameTime.exe")
RELAY = os.path.join(os.path.dirname(EXE), "relay.vbs")
WSCRIPT = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")

sys.path.insert(0, HERE)
os.environ["RENAMETIME_HOME"] = os.path.join(tempfile.gettempdir(), "rt_relay_import_unused")
import rename_time as rt  # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % name)
    else:
        FAIL += 1
        print("  FAIL  %s  %s" % (name, detail))


def mkhome():
    home = tempfile.mkdtemp(prefix="rt_relay_home_")
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"date_source": "modified", "date_format": "%Y%m%d",
                   "separator": " ", "direct_mode": True,
                   "show_result": False, "record_history": False},
                  f, ensure_ascii=False)
    return home


def mkfiles(n, prefix="文档"):
    d = tempfile.mkdtemp(prefix="rt_relay_data_")
    out = []
    for i in range(n):
        p = os.path.join(d, "%s_%02d.txt" % (prefix, i))
        with open(p, "w", encoding="utf-8") as f:
            f.write("x")
        out.append(p)
    return d, out


def wait_renamed(data, old_count, timeout=20.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        left = [x for x in os.listdir(data) if x.endswith(".txt") and not x[:1].isdigit()]
        if len(left) == 0:
            return True, time.time() - t0
        time.sleep(0.05)
    return False, time.time() - t0


def relay(home, path):
    env = dict(os.environ, RENAMETIME_HOME=home)
    return subprocess.Popen([WSCRIPT, "//nologo", "//B", RELAY, path],
                            env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def drain(home):
    env = dict(os.environ, RENAMETIME_HOME=home)
    return subprocess.run([EXE, "--drain"], env=env, capture_output=True, timeout=60)


def log_text(home):
    p = os.path.join(home, "launch.log")
    if not os.path.exists(p):
        return ""
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def wait_gone(path, timeout=4.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not os.path.exists(path):
            return True
        time.sleep(0.03)
    return False


def main():
    if not os.path.basename(EXE).lower().endswith(".exe") or not os.path.exists(RELAY):
        print("需要打包后的 RenameTime.exe 与同目录 relay.vbs：%s / %s" % (EXE, RELAY))
        return 2

    print("== A. 12 个文件并发右键（12 个 relay → 1 个主进程） ==")
    home = mkhome()
    data, paths = mkfiles(12)
    t0 = time.time()
    procs = [relay(home, p) for p in paths]
    rcs = [p.wait(timeout=30) for p in procs]
    t_spawn = time.time()
    ok, _ = wait_renamed(data, 12)
    el = (time.time() - t0) * 1000
    got = sorted(os.listdir(data))
    print("  总耗时 %.0f ms（其中 relay 投递 %.0f ms）  目录: %s"
          % (el, (t_spawn - t0) * 1000, got[:4]))
    check("12 个 relay 全部成功退出", rcs == [0] * 12, "rc=%r" % (set(rcs),))
    check("12 个文件全部重命名", ok, str(got))
    check("重命名结果带日期前缀", sum(1 for x in got if x.endswith(".txt") and x[:8].isdigit()) == 12, str(got))
    log = log_text(home)
    starts = log.count("启动 argv=")
    check("只启动了 1 个 RenameTime 进程", starts == 1, "启动次数=%d\n%s" % (starts, log[-900:]))
    check("消费掉全部 12 个路径", "收齐 12 个路径" in log, log[-600:])
    check("relay.lock 已释放", wait_gone(os.path.join(home, "relay.lock")))
    check("queue 目录已清空", os.listdir(os.path.join(home, "queue")) == [])
    check("batch.lock 已释放", wait_gone(os.path.join(home, "batch.lock")))
    check("耗时在 3 秒内", el < 3000, "%.0f ms" % el)
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(data, ignore_errors=True)

    print("\n== B. 残留 relay.lock（主程序异常退出）自动恢复 ==")
    home = mkhome()
    data, paths = mkfiles(1)
    lock = os.path.join(home, "relay.lock")
    with open(lock, "w") as f:
        f.write("1")
    old = time.time() - 120
    os.utime(lock, (old, old))
    p = relay(home, paths[0])
    p.wait(timeout=30)
    ok, _ = wait_renamed(data, 1)
    check("陈旧锁被清理并正常改名", ok, str(os.listdir(data)))
    check("锁文件已释放", wait_gone(lock))
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(data, ignore_errors=True)

    print("\n== C. 上一批残留的 queue 文件会被下一批顺带处理 ==")
    home = mkhome()
    data, paths = mkfiles(2)
    qdir = os.path.join(home, "queue")
    os.makedirs(qdir, exist_ok=True)
    with open(os.path.join(qdir, "leftover1.tmp"), "w", encoding="utf-16") as f:
        f.write(paths[1])
    p = relay(home, paths[0])
    p.wait(timeout=30)
    ok, _ = wait_renamed(data, 2)
    check("新路径与残留路径都被改名", ok, str(os.listdir(data)))
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(data, ignore_errors=True)

    print("\n== D. 直接 --drain 读取预置队列 ==")
    home = mkhome()
    data, paths = mkfiles(2)
    qdir = os.path.join(home, "queue")
    os.makedirs(qdir, exist_ok=True)
    for i, p in enumerate(paths):
        with open(os.path.join(qdir, "q%d.tmp" % i), "w", encoding="utf-16") as f:
            f.write(p)
    r = drain(home)
    got = sorted(os.listdir(data))
    check("--drain 退出码 0", r.returncode == 0, "%d" % r.returncode)
    check("2 个文件均被改名", all(x[:8].isdigit() for x in got), str(got))
    check("queue 清空", os.listdir(qdir) == [])
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(data, ignore_errors=True)

    print("\n== E. relay 收到不存在的路径：记录原因且不死锁 ==")
    home = mkhome()
    p = relay(home, "Z:\\不存在的路径\\x.txt")
    p.wait(timeout=30)
    time.sleep(1.5)
    log = log_text(home)
    check("记录了失败/跳过信息", "跳过" in log or "路径不存在" in log or "失败" in log, log[-500:])
    check("relay.lock 已释放", not os.path.exists(os.path.join(home, "relay.lock")))
    shutil.rmtree(home, ignore_errors=True)

    print("\n结果：%d 通过，%d 失败" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
