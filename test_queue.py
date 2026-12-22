#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批次队列自测：坏行容忍、并发追加、残留锁恢复。

背景（2026-12-21 线上故障）：
资源管理器一次选中约 40 个文件时，40 个进程同时往 batch_queue.txt 追加，
Windows 上的追加不是原子操作，写坏了其中一行（UTF-8 被从汉字中间截断）。
旧版 read_queue 严格解码整批内容，一行坏数据导致整批崩溃；且崩溃发生在
清理陈旧队列之前，坏队列一直留着，之后每次右键都报同样的错。

运行：python test_queue.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# 放在系统临时目录：避免工作区内的文件删除钩子干扰多进程测试
SANDBOX = tempfile.mkdtemp(prefix="rt_queue_test_")
HOME = os.path.join(SANDBOX, "home")
os.environ["RENAMETIME_HOME"] = HOME
sys.path.insert(0, HERE)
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


def reset_home():
    if os.path.isdir(HOME):
        shutil.rmtree(HOME, ignore_errors=True)
    os.makedirs(HOME, exist_ok=True)


# 子进程：走真实的 queue_paths 追加一行，模拟资源管理器为每个文件起一个进程
_CHILD = r'''
import os, sys, traceback
sys.path.insert(0, sys.argv[1])
import rename_time as rt
try:
    ok = rt.queue_paths([sys.argv[2]])
except BaseException:
    traceback.print_exc()
    sys.exit(1)
sys.exit(0 if ok else 3)
'''


def main():
    print("== 1. 坏行容忍（复现线上那份队列） ==")
    reset_home()
    good1 = "D:\\sync\\BaiduSyncdisk\\4 安全\\安全收文\\安全new\\2026年重要气象报告第二十九期.pdf"
    good2 = "D:\\sync\\BaiduSyncdisk\\4 安全\\安全收文\\安全new\\关于印发温州市岁末年初安全生产专项整治行动方案的通知.pdf"
    # 坏行：汉字「的」=UTF-8 E7 9A 84，从中间截断只剩 9A 84
    bad = b"\x9a\x84\xe9\x80\x9a\xe7\x9f\xa5.pdf"
    raw = good1.encode("utf-8") + b"\r\n" + good2.encode("utf-8") + b"\r\n" + bad + b"\r\n"
    with open(rt._queue_path(), "wb") as f:
        f.write(raw)

    got = rt.read_queue()
    check("read_queue 不崩溃", True)
    check("保留 2 条有效路径", len(got) == 2, repr(got))
    check("坏行被丢弃", all(s in (good1, good2) for s in got), repr(got))

    taken = rt.take_queue()
    check("take_queue 同样容忍坏行", len(taken) == 2, repr(taken))
    check("take_queue 后队列文件被取走", not os.path.exists(rt._queue_path()))

    print("== 2. 并发追加不丢行、不损坏 ==")
    python = sys.executable
    for rnd in range(3):
        reset_home()
        paths = ["D:\\sync\\BaiduSyncdisk\\Gongluchu\\4 安全\\安全收文\\安全new\\"
                 "关于做好%s工作的通知_签批文件_%06d.pdf" % ("低温雨雪冰冻天气防御" * 4, i)
                 for i in range(25)]
        procs = [subprocess.Popen([python, "-c", _CHILD, HERE, p],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for p in paths]
        outs = [p.communicate() for p in procs]
        rcs = [p.returncode for p in procs]
        err_txt = "".join(e for _, e in outs if e.strip())[:400]
        got = rt.read_queue()
        check("第%d轮 25 个进程全部投递成功" % (rnd + 1), rcs == [0] * 25,
              "rc=%r %s" % (set(rcs), err_txt))
        check("第%d轮 25 条路径全部收齐且无损坏" % (rnd + 1),
              sorted(got) == sorted(paths),
              "期望 25 条，实际 %d 条，差集 %r" % (len(got), set(paths) - set(got)))
        check("第%d轮 队列锁已释放" % (rnd + 1),
              not os.path.exists(rt._queue_lock_path()))

    print("== 3. 残留队列锁自动恢复 ==")
    reset_home()
    # 写一个不存在的 PID 当持有者
    dead_pid = 999999
    with open(rt._queue_lock_path(), "w", encoding="ascii") as f:
        f.write("%d 0\n" % dead_pid)
    ok = rt.queue_paths(["D:\\tmp\\test.txt"])
    check("残留锁下仍能写入成功", ok)
    check("残留锁已被清理", not os.path.exists(rt._queue_lock_path()))
    check("队列内容正确", rt.read_queue() == ["D:\\tmp\\test.txt"])

    print("== 4. 陈旧队列清理（>30 秒） ==")
    reset_home()
    with open(rt._queue_path(), "w", encoding="utf-8") as f:
        f.write("D:\\stale\\old.txt\n")
    old = os.path.getmtime(rt._queue_path()) - 120
    os.utime(rt._queue_path(), (old, old))
    rt.queue_paths(["D:\\tmp\\new.txt"])
    check("陈旧队列被清掉，只留新路径", rt.read_queue() == ["D:\\tmp\\new.txt"])

    print("\n结果：%d 通过，%d 失败" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
