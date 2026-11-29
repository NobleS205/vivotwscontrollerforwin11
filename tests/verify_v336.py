"""
v3.38 验证：显示版本调整为 V11.46.41。

本脚本只校验版本号本身，不看功能（功能回归见 v3.17 ~ v3.35）：
  1. appmeta.APP_VERSION 与关于页文案
  2. README 顶部更新要点 / 页脚版本
  3. VERSION.txt 的显示版本与包标记
  4. 历史测试脚本里的版本断言已同步（避免下次回归误报）

运行：python3 tests/verify_v336.py
"""

from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import appmeta  # noqa: E402

TOTAL = 0
FAILED = 0


def check(cond: bool, label: str, detail: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    if cond:
        print(f"[ OK ] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f" -> {detail}" if detail else ""))


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


print("== 1. appmeta ==")
check(appmeta.APP_VERSION == "11.46.41", "APP_VERSION == 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致",
      appmeta.version_text())

print("== 2. README ==")
readme = read("README.md")
head = readme.split("### v3.35")[0]
check("### v3.42" in head, "v3.42 条目仍在（v3.43 之后不删历史）")
check("V11.46.30" in head, "v3.42 条目写明 V11.46.30")
check("本软件版本：**v11.46.41**" in readme, "README 页脚版本同步")
check(readme.count("### v3.35") == 1, "v3.35 历史条目保留未删")

print("== 3. VERSION.txt ==")
version_txt = read("VERSION.txt")
check("显示版本（关于页显示）: V11.46.41" in version_txt, "显示版本行")
check("构建版本（本包标记）  : v3.53" in version_txt, "包标记为 v3.53")
check("本包内容为 v3.53" in version_txt, "包内容标题为 v3.53")
# 不再硬编码当天日期（每发一版都要改一次，纯维护噪音）。
# 这里只要求：格式合法、且不早于 2026-11（早于它说明构建时间行被改回旧值了）。
m = re.search(r"构建时间\s*:\s*(\d{4})-(\d{2})-(\d{2})", version_txt)
check(bool(m) and (int(m.group(1)), int(m.group(2))) >= (2026, 11),
      "构建时间格式正确且已更新", m.group(0) if m else "没找到构建时间行")

print("== 4. 测试脚本同步 ==")
stale = []
for name in sorted(os.listdir(os.path.join(ROOT, "tests"))):
    if not re.fullmatch(r"verify_v3\d+\.py", name) or name == "verify_v336.py":
        continue
    body = read(os.path.join("tests", name))
    if "11.45.86" in body or "11.45.85" in body or "11.45.81" in body:
        stale.append(name)
check(not stale, "历史测试无旧版本断言残留", ", ".join(stale))
check("11.46.41" in read("tests/verify_v335.py"), "v3.35 测试已同步到新版本")

print()
if FAILED:
    print(f"{FAILED}/{TOTAL} 项失败")
    sys.exit(1)
print(f"全部通过（{TOTAL} 项，版本号调整）")
