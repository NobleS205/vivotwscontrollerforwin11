"""
v3.33 验证：打包后自动生成桌面快捷方式。

背景：
  - v3.32 起 EXE 会复制到项目根目录，但用户仍要进目录双击，或先点 run.bat；
  - 目标是把「双击桌面图标就启动」这一步补齐，并且在换目录 / 重新解压后
    仍然指向正确的 exe。

本脚本覆盖（Linux 上可跑，真实创建 lnk 的部分用替身验证决策逻辑）：
  1. 版本号：appmeta / README / VERSION.txt 三处一致（V11.46.41 / v3.38）
  2. 路径：源码运行不建快捷方式；桌面目录有回退；lnk 名固定
  3. PowerShell 脚本：单引号转义、五个占位符齐全
  4. ensure 决策：首次创建 / 用户删除后不重建 / 已存在时走修正
  5. 非 Windows 直接跳过，不抛异常
  6. build.bat：第 5 步调用 python -m ui.shortcut，失败有兜底提示
  7. app.py：启动后延迟调用，且只在打包版生效

运行：python3 tests/verify_v333.py
"""

from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import appmeta  # noqa: E402
from ui import shortcut as sc  # noqa: E402

FAILS: list[str] = []


def check(cond, desc: str, extra: str = "") -> None:
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILS.append(desc)


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# 1. 版本号
# --------------------------------------------------------------------------- #
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本为 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页版本文案一致")

readme = read("README.md")
check("### v3.33" in readme.split("### v3.32")[0], "README 顶部是 v3.33 更新要点")
check("桌面" in readme and "快捷方式" in readme, "README 写明了桌面快捷方式")

version_txt = read("VERSION.txt")
check("v3.50" in version_txt and "V11.46.41" in version_txt,
      "VERSION.txt 版本标记一致")

# --------------------------------------------------------------------------- #
# 2. 路径
# --------------------------------------------------------------------------- #
check(sc.exe_path() == "", "源码运行不返回 exe（避免指向 python.exe）")
check(sc.LNK_NAME.endswith(".lnk") and "VivoPods" in sc.LNK_NAME,
      "快捷方式名固定", sc.LNK_NAME)
check(sc.lnk_path().endswith("Desktop" + os.sep + sc.LNK_NAME),
      "非 Windows 下桌面目录回退到 ~/Desktop", sc.lnk_path())
check("C:\\Users" not in read("ui/shortcut.py"), "没有硬编码用户路径")

quoted = sc._ps_quote(r"C:\a b\it's.exe")
check(quoted == r"'C:\a b\it''s.exe'", "PowerShell 单引号转义正确", quoted)

for token in ("@LNK@", "@EXE@", "@WORKDIR@", "@DESC@", "@FORCE@"):
    check(token in sc._PS_TEMPLATE, f"脚本模板含 {token}")
check("IconLocation" in sc._PS_TEMPLATE, "图标取自 exe 自身（不是默认图标）")
check("WorkingDirectory" in sc._PS_TEMPLATE, "工作目录指向 exe 所在目录")

# --------------------------------------------------------------------------- #
# 3. ensure 决策（替身）
# --------------------------------------------------------------------------- #
tmp = tempfile.mkdtemp(prefix="v333_")
fake_exe = os.path.join(tmp, "VivoPodsCC.exe")
with open(fake_exe, "wb") as fh:
    fh.write(b"MZ")

_orig = (sc.IS_WINDOWS, sc.desktop_dir, sc.exe_path, sc.create_shortcut)
calls: list[tuple] = []


def fake_create(exe="", force=False):
    calls.append((exe, force))
    return True, "created"


try:
    sc.IS_WINDOWS = True
    sc.desktop_dir = lambda: tmp
    sc.exe_path = lambda: fake_exe
    sc.create_shortcut = fake_create

    # a) 首次：桌面没有 lnk，配置里也没记录 → 创建
    calls.clear()
    got = sc.ensure_desktop_shortcut("")
    check(got == fake_exe and len(calls) == 1, "首次运行创建快捷方式", got)

    # b) 用户删掉了（配置里记着同一个 exe）→ 不再重建
    calls.clear()
    got = sc.ensure_desktop_shortcut(fake_exe)
    check(got == fake_exe and not calls, "手动删除后不反复生成", got)

    # c) 快捷方式还在，但记的是旧目录 → 交给 create 修正
    calls.clear()
    link = os.path.join(tmp, sc.LNK_NAME)
    with open(link, "wb") as fh:
        fh.write(b"lnk")
    got = sc.ensure_desktop_shortcut(os.path.join(tmp, "old", "VivoPodsCC.exe"))
    check(got == fake_exe and len(calls) == 1, "换目录后修正指向", got)
finally:
    os.remove(os.path.join(tmp, sc.LNK_NAME)) if os.path.exists(
        os.path.join(tmp, sc.LNK_NAME)) else None
    sc.IS_WINDOWS, sc.desktop_dir, sc.exe_path, sc.create_shortcut = _orig

check(sc.ensure_desktop_shortcut("") == "", "非 Windows 直接返回空（不抛异常）")
ok, msg = sc.create_shortcut(fake_exe)
check(not ok and "Windows" in msg, "非 Windows 创建失败且提示明确", msg)

# --------------------------------------------------------------------------- #
# 4. build.bat / app.py 接入
# --------------------------------------------------------------------------- #
bat = read("build.bat")
check("[5/5]" in bat, "build.bat 增加第 5 步")
check("python -m ui.shortcut" in bat, "build.bat 调用 ui.shortcut 建快捷方式")
check("if errorlevel 1 goto shortcutfail" in bat, "快捷方式失败不影响 EXE 产物")
check(":shortcutfail" in bat and "You can still run" in bat,
      "失败时提示可直接运行 exe")
check("copy /y \"dist\\VivoPodsCC.exe\" \"VivoPodsCC.exe\"" in bat,
      "仍会把 exe 复制到根目录")

app_py = read("app.py")
check("_ensure_desktop_shortcut" in app_py, "app.py 接入启动自检")
check("QTimer.singleShot(1200, self._ensure_desktop_shortcut)" in app_py,
      "延后 1.2s 执行，不阻塞首屏")
check("shortcut.exe_path()" in app_py, "只在打包版生效（有 exe 才建）")

# --------------------------------------------------------------------------- #
# 5. 打包：spec 收齐 ui 子模块
# --------------------------------------------------------------------------- #
spec = read("VivoPodsCC.spec")
check('collect_submodules("ui")' in spec, "spec 会收集 ui 包（含 shortcut.py）")

print()
if FAILS:
    print(f"{len(FAILS)} 项失败：")
    for name in FAILS:
        print("  -", name)
    raise SystemExit(1)
print("全部通过")
