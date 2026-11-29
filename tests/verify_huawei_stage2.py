"""
Stage 2 self-test: verify the huawei/ protocol layer + bridge + controller
with ALL third-party runtime dependencies blocked (PySide6 stubbed).

Checks:
  1. compileall passes for huawei/
  2. vendor import intact (registry, driver construct)
  3. feature matrix honest (Pro5: noise yes; FreeClip2: noise no; both: no find/spatial)
  4. frame roundtrip byte-identical (codec reuse proof)
  5. controller construct + demo connect → signals flow correctly
  6. demo set_noise/set_eq/set_game mutate state and re-emit
"""

import os
import sys
import threading
import time

# ---- Block real third-party runtime deps (only vendored stdlib allowed) ----
# (PySide6 is the only third-party dep the huawei/ layer imports)
try:
    import PySide6  # noqa
except ImportError:
    pass

# Minimal QtCore stub that behaves like QObject/Signal (thread-safe emit)
import types as _types

if "PySide6" not in sys.modules:
    class _Signal:
        def __init__(self, *types_):
            self._types = types_
            self._handlers = []
            self._lock = threading.Lock()

        def connect(self, fn):
            with self._lock:
                self._handlers.append(fn)

        def emit(self, *args):
            with self._lock:
                handlers = list(self._handlers)
            for fn in handlers:
                fn(*args)

    class _QObject:
        def __init__(self, *a, **k):
            pass

    class _PySide6(_types.ModuleType):
        pass

    _m = _PySide6("PySide6")
    _qc = _types.ModuleType("PySide6.QtCore")
    _qc.Signal = _Signal
    _qc.QObject = _QObject
    _m.QtCore = _qc
    sys.modules["PySide6"] = _m
    sys.modules["PySide6.QtCore"] = _qc


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "huawei", "vendor"))

results = []


def check(name, cond, extra=""):
    results.append((name, cond, extra))
    print(("PASS" if cond else "FAIL"), "-", name, (f"({extra})" if extra else ""))


# ---- 1. compileall ----
import py_compile


def _compile_tree():
    ok = True
    for base, dirs, files in os.walk(os.path.join(ROOT, "huawei")):
        if "__pycache__" in base:
            continue
        for fn in files:
            if fn.endswith(".py"):
                p = os.path.join(base, fn)
                try:
                    py_compile.compile(p, doraise=True)
                except Exception:
                    ok = False
    return ok


check("compileall huawei/", _compile_tree())

# ---- 2. vendor import ----
from openfreebuds.driver.constants import DEVICE_TO_DRIVER_MAP  # noqa: E402
from openfreebuds.driver.huawei.driver.per_model.buds_pro_5 import OfbDriverHuaweiPro5  # noqa: E402
from openfreebuds.driver.huawei.driver.per_model.free_clip_2 import OfbDriverHuaweiFreeClip2  # noqa: E402

check("registry 22 entries", len(DEVICE_TO_DRIVER_MAP) == 22, str(len(DEVICE_TO_DRIVER_MAP)))

# ---- 3. feature matrix honesty ----
from huawei.huawei_features import resolve  # noqa: E402

fs_pro5 = resolve("HUAWEI FreeBuds Pro 5")
fs_clip2 = resolve("HUAWEI FreeClip 2")
check("Pro5 has noise", fs_pro5.has("noise"))
check("Pro5 has eq/wear/dual/game", all(fs_pro5.has(f) for f in ("eq", "wear", "dual", "game")))
check("Pro5 no find/spatial", not fs_pro5.has("find") and not fs_pro5.has("spatial"))
check("FreeClip2 no noise", not fs_clip2.has("noise"))
check("FreeClip2 no find/spatial", not fs_clip2.has("find") and not fs_clip2.has("spatial"))

# ---- 4. frame roundtrip ----
from huawei.huawei_protocol import HuaweiSppPackage  # noqa: E402

BLOB = b"\x5a\x00\x09\x00\x01\x08\x01\x00\x02\x00\x03\x00\xfb\xb9"
parsed = HuaweiSppPackage.from_bytes(BLOB)
blob = parsed.to_bytes()
check("frame roundtrip byte-identical", blob == BLOB,
      blob.hex())
check("roundtrip params intact (read_rq empties)", parsed.parameters == {1: b"", 2: b"", 3: b""},
      str({k: v.hex() for k, v in parsed.parameters.items()}))

# ---- 5. controller + demo signal flow ----
from huawei.controller import EarbudController, UNKNOWN  # noqa: E402

from PySide6.QtCore import QCoreApplication  # noqa: E402
_app = QCoreApplication.instance() or QCoreApplication([])


def wait(sec: float) -> None:
    """等待期间持续处理 Qt 事件：信号是从 demo 线程投递到主线程的，
    没有事件循环（原来的 time.sleep）根本收不到。"""
    end = time.time() + sec
    while time.time() < end:
        _app.processEvents()
        time.sleep(0.01)


ctrl = EarbudController()
events = []
lock = threading.Lock()

def on_battery(*args):
    with lock:
        events.append(("battery", args))


def on_noise(v):
    with lock:
        events.append(("noise", v))


def on_eq(v):
    with lock:
        events.append(("eq", v))


def on_game(v):
    with lock:
        events.append(("game", v))


def on_wear(l, r):
    with lock:
        events.append(("wear", (l, r)))


def on_fw(v):
    with lock:
        events.append(("firmware", v))


def on_multi(v):
    with lock:
        events.append(("multipoint", v))


def on_conn(v):
    with lock:
        events.append(("connected", v))


ctrl.battery.connect(on_battery)
ctrl.noise_mode.connect(on_noise)
ctrl.eq_mode.connect(on_eq)
ctrl.game_mode.connect(on_game)
ctrl.wear.connect(on_wear)
ctrl.firmware.connect(on_fw)
ctrl.multipoint.connect(on_multi)
ctrl.connected.connect(on_conn)

ctrl.connect_demo()
wait(1.2)  # 等初始状态包（connect 后 0.15s 推一包，controller 处理）

with lock:
    bat = [e for e in events if e[0] == "battery"]
    noise = [e for e in events if e[0] == "noise"]
    eq = [e for e in events if e[0] == "eq"]
    game = [e for e in events if e[0] == "game"]
    wear = [e for e in events if e[0] == "wear"]
    fw = [e for e in events if e[0] == "firmware"]
    multi = [e for e in events if e[0] == "multipoint"]
    conn = [e for e in events if e[0] == "connected"]

check("demo connected", conn and conn[-1][1] is True)
check("demo battery signal", bat and bat[-1][1][0] == 85 and bat[-1][1][2] == 94 and bat[-1][1][4] == 72,
      str(bat[-1][1]) if bat else "no battery event")
check("demo noise=transparency(2)", noise and noise[-1][1] == 2, str(noise[-1][1]) if noise else "none")
check("demo eq=default(0)", eq and eq[-1][1] == 0, str(eq[-1][1]) if eq else "none")
check("demo game=on(1)", game and game[-1][1] == 1, str(game[-1][1]) if game else "none")
check("demo wear worn/worn", wear and wear[-1][1] == ("worn", "worn"), str(wear[-1][1]) if wear else "none")
check("demo firmware", fw and fw[-1][1] == "1.0.0.182", str(fw[-1][1]) if fw else "none")
check("demo multipoint 2 rows", multi and len(multi[-1][1]) == 2, str(multi[-1][1]) if multi else "none")
if multi:
    first = multi[-1][1][0]
    check("demo multipoint active first", first.get("status") == 2 and first.get("active") is True,
          str(first))

# ---- 6. demo controls ----
ctrl.set_noise(0)     # ANC
ctrl.set_game(False)  # 关低延迟
ctrl.set_eq(1)        # 超重低音
wait(0.6)
with lock:
    noise = [e for e in events if e[0] == "noise"]
    game = [e for e in events if e[0] == "game"]
    eq = [e for e in events if e[0] == "eq"]
check("set_noise→ANC(0)", noise and noise[-1][1] == 0, str(noise[-1][1]) if noise else "none")
check("set_game→off(0)", game and game[-1][1] == 0, str(game[-1][1]) if game else "none")
check("set_eq→hardbass(1)", eq and eq[-1][1] == 1, str(eq[-1][1]) if eq else "none")

ctrl.disconnect()
wait(0.3)

print("\n==== SUMMARY ====")
fails = [r for r in results if not r[1]]
print(f"{len(results) - len(fails)}/{len(results)} passed")
if fails:
    for name, _, extra in fails:
        print("FAILED:", name, extra)
    sys.exit(1)
print("ALL PASS")
