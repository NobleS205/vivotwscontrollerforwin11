"""
v3.28 验证：后台常驻保护（崩溃不退出 / 被杀能自愈 / 可追溯）。

覆盖点：
  1. 日志与状态目录落在 %LOCALAPPDATA%\\VivoPodsCC\\
  2. excepthook / threading.excepthook 只记录、不让进程退出
  3. faulthandler 打开（crash.log 可写）、install 幂等
  4. 「干净退出」标记必须 pid 对得上（第二个实例的退出不能污染第一个）
  5. 心跳能读到 RSS、能写日志
  6. 看门狗等待已退出进程立即返回；重启历史 1 小时内限 3 次
  7. 重新拉起的命令行不带 --watchdog，但保留其它参数
  8. 单实例：第二个进程能连上并自动退出，第一个不受影响
  9. 托盘自愈不抛异常
 10. 整个 app 能无头启动，并写出「启动 / 心跳」记录

运行：QT_QPA_PLATFORM=offscreen python3 tests/verify_v328.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = os.path.join(tempfile.gettempdir(), "vp328_state")
shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP, exist_ok=True)
os.environ["LOCALAPPDATA"] = TMP          # 让所有日志落到临时目录

from PySide6.QtWidgets import QApplication  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


app = QApplication.instance() or QApplication(sys.argv)

from ui import keepalive as ka  # noqa: E402

print("\n== 1. 目录与日志 ==")
d = ka.state_dir()
check(d.startswith(TMP), "状态目录跟随 LOCALAPPDATA", d)
ka.install_crash_guard()
ka.log_runtime("单元测试：这是一条运行时日志")
rt = os.path.join(d, "runtime.log")
check(os.path.exists(rt), "runtime.log 已创建")
check("单元测试" in open(rt, encoding="utf-8").read(), "runtime.log 内容正确")

print("\n== 2. 异常只记录、不退出 ==")
try:
    raise ValueError("boom-for-test")
except ValueError:
    sys.excepthook(*sys.exc_info())
crash = os.path.join(d, "crash.log")
check(os.path.exists(crash) and "boom-for-test" in open(crash, encoding="utf-8").read(),
      "crash.log 记录了槽函数异常")

import threading  # noqa: E402


def _thread_boom() -> None:
    raise RuntimeError("thread-boom")


t = threading.Thread(target=_thread_boom, name="t-boom")
t.start()
t.join()
time.sleep(0.2)
check("thread-boom" in open(crash, encoding="utf-8").read(), "后台线程异常也被记录")

before = os.path.getsize(crash)
ka.install_crash_guard()
ka.install_crash_guard()
check(os.path.getsize(crash) == before, "install_crash_guard 幂等（不重复写）")

print("\n== 3. 干净退出标记按 pid 校验 ==")
ka.mark_clean_exit()
check(ka._clean_exit_after(time.time() - 5, os.getpid()), "本进程的退出标记有效")
check(not ka._clean_exit_after(time.time() - 5, os.getpid() + 12345),
      "别的 pid 的标记不算数")
check(not ka._clean_exit_after(time.time() + 5, os.getpid()),
      "标记时间早于启动时间时不算数")

print("\n== 4. 心跳 / 内存 ==")
rss = ka.rss_mb()
check(rss > 0, "RSS 读数可用", f"{rss:.1f}MB")
ka.log_heartbeat()
check("心跳" in open(rt, encoding="utf-8").read(), "心跳写入 runtime.log")

print("\n== 5. 看门狗基础件 ==")
p = subprocess.Popen([sys.executable, "-c", "pass"])
p.wait()
t0 = time.time()
ka._wait_process_exit(p.pid)
check(time.time() - t0 < 3.0, "已退出进程立即返回（不用傻等）", f"{time.time() - t0:.2f}s")

hist = []
for _ in range(4):
    hist = ka._record_restart()
check(len(hist) == 4, "重启历史累计正确", str(len(hist)))
check(ka._recent_restarts() == 4, "1 小时内重启次数可读", str(ka._recent_restarts()))

print("\n== 6. 看门狗判定 ==")
cases = [
    ((True, True, 0), "none"),
    ((True, False, 0), "none"),
    ((False, False, 0), "external-kill"),      # 手动杀 / 安全软件 → 不重启
    ((False, True, 0), "restart"),             # 崩溃 → 拉起
    ((False, True, 2), "restart"),
    ((False, True, 3), "stop-loop"),           # 崩溃循环 → 停
]
for args, want in cases:
    got = ka.decide_action(*args)
    check(got == want, f"decide_action{args} == {want}", got)

old_argv = sys.argv
sys.argv = ["app.py", "--demo", "--watchdog", "123", "1.0", "0"]
argv = ka._relaunch_argv()
sys.argv = old_argv
check("--watchdog" not in argv, "重新拉起的命令行去掉 --watchdog", str(argv))
check("--demo" in argv, "其它参数保留", str(argv))
check(not any(a in ("123", "1.0", "0") for a in argv),
      "看门狗的位置参数也一并丢掉", str(argv))
check(any(a.endswith("app.py") for a in argv), "指向 app.py 入口", str(argv))

print("\n== 7. 托盘自愈 ==")
from ui.tray import TrayController, _shell_tray_hwnd  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402

s = QSettings(QSettings.IniFormat, QSettings.UserScope, "VivoPodsCC", "t_v328")
s.setValue("dark", True)
s.setValue("collapsed", False)
hub = PodsHub()
win = FlyoutWindow(hub, s)
tray = TrayController(app, win, hub, s)
try:
    tray._self_heal()
    tray._self_heal()
    ok = True
    err = ""
except Exception as exc:      # noqa: BLE001
    ok, err = False, str(exc)
check(ok, "自愈检查不抛异常", err)
check(isinstance(tray._heal_count, int), "自愈计数可读", str(tray._heal_count))
check(not _shell_tray_hwnd() if sys.platform != "win32" else True,
      "非 Windows 下任务栏句柄安全返回 0")

print("\n== 8. 单实例 + 端到端启动 ==")
env = os.environ.copy()
env["LOCALAPPDATA"] = TMP
env["QT_QPA_PLATFORM"] = "offscreen"
env["PYTHONPATH"] = ROOT

first = subprocess.Popen([sys.executable, "app.py", "--demo"], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
time.sleep(5)
check(first.poll() is None, "第一个实例仍在运行")

second = subprocess.Popen([sys.executable, "app.py", "--demo"], cwd=ROOT, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
try:
    code2 = second.wait(timeout=12)
except subprocess.TimeoutExpired:
    second.kill()
    code2 = None
check(code2 == 0, "第二个实例自行退出（不产生第二个托盘）", str(code2))
check(first.poll() is None, "第一个实例未受影响")

content = open(rt, encoding="utf-8").read()
check(content.count("启动 pid=") == 1,
      "只有第一实例记录启动（第二实例在装守卫前就退出了）",
      str(content.count("启动 pid=")))

first.terminate()
try:
    first.wait(timeout=10)
except subprocess.TimeoutExpired:
    first.kill()
time.sleep(0.5)
# 被外部 terminate（等价于任务管理器结束进程）→ 不应留下 clean 标记，
# 看门狗据此判定「外部结束」，不自动重启。
check(not ka._clean_exit_after(time.time() - 120, first.pid),
      "外部结束不写 clean 标记（看门狗不会误重启）")

err = b""
try:
    err = first.stderr.read() if first.stderr else b""
except Exception:
    pass
check(b"Traceback" not in err, "启动 / 退出过程无未捕获异常",
      err.decode("utf-8", "replace")[-300:])

print("\n" + "=" * 60)
if FAILS:
    print(f"失败 {len(FAILS)} 项：")
    for f in FAILS:
        print("  -", f)
    raise SystemExit(1)
print("全部通过（v3.28 常驻保护）")
