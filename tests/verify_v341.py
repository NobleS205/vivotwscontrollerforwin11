"""
v3.41 验证：二级菜单清理 + 两款耳机实拍图 + 版本号回退。

用户要求三件事：
  1. 二级菜单里删掉「记录控制中心检测日志」
  2. 显示版本改为 V11.46.41
  3. 连上 OPPO Enco X4 → 显示 X4 图；连上华为 FreeBuds 5 Pro → 显示 5 Pro 图；
     别的型号不换图（宁可没有，也不能拿错型号的图）

本脚本覆盖（Linux 可跑，Qt offscreen）：
  1. 版本号三处一致（V11.46.41 / v3.41）
  2. 菜单里没有「记录控制中心检测日志」，且其它项仍在
  3. photo_for：两款命中（含大小写、左右耳、演示后缀），相邻型号不误伤
  4. 图片资源存在、RGBA、透明底、非空白
  5. 面板接线：HEAD 图与断开页大图同步切换；断开恢复默认
  6. 文档记录

运行：python3 tests/verify_v341.py
"""

from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PIL import Image  # noqa: E402

import appmeta  # noqa: E402
from pods.hub import PodsHub  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

TOTAL = 0
FAILED = 0


def check(ok, label, detail="") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    if ok:
        print(f"[ OK ] {label}")
    else:
        FAILED += 1
        print(f"[FAIL] {label}" + (f"  → {detail}" if detail else ""))


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


app = QApplication.instance() or QApplication([])

print("== 1. 版本号 ==")
check(appmeta.APP_VERSION == "11.46.41", "APP_VERSION 为 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案同步",
      appmeta.version_text())
version_txt = read("VERSION.txt")
check("显示版本（关于页显示）: V11.46.41" in version_txt, "VERSION.txt 显示版本")
check("构建版本（本包标记）  : v3.53" in version_txt, "包标记为 v3.53")
check("本包内容为 v3.53" in version_txt, "包内容标题为 v3.53")
check("本软件版本：**v11.46.41**" in read("README.md"), "README 页脚版本")
check("### v3.41" in read("README.md").split("### v3.40")[0], "README 有 v3.41 条目")

print()
print("== 2. 二级菜单 ==")


def make_window():
    st = QSettings(os.path.join(tempfile.gettempdir(), "v341_t.ini"),
                   QSettings.IniFormat)
    st.clear()
    win = FlyoutWindow(PodsHub(), st)
    return win, win._build_menu()


win, menu = make_window()
texts = [a.text() for a in win.findChildren(QAction)]
flat = " | ".join(texts)
check("记录控制中心检测日志" not in flat, "菜单里已无「记录控制中心检测日志」", flat)
check("音频链路信息…" in flat, "音频链路信息仍在", flat)
check("自动识别并连接耳机" in flat, "自动识别开关仍在", flat)
check("深色模式" in flat, "深色模式仍在", flat)
check("关闭按钮行为" in flat, "关闭按钮行为仍在", flat)
check(win._toggle_cc_log.__doc__ is not None, "日志开关接口保留（供托盘调用）")
check(win.settings.value("ccwatch_log", True, type=bool) is True,
      "日志设置项默认仍为开")

print()
print("== 3. 型号 → 图片映射 ==")
PF = FlyoutWindow.photo_for
CASES = [
    ("OPPO Enco X4", "assets/oppo_enco_x4.png"),
    ("oppo enco x4", "assets/oppo_enco_x4.png"),
    ("OPPO Enco X4 (L)", "assets/oppo_enco_x4.png"),
    ("OPPO Enco X4（演示）", "assets/oppo_enco_x4.png"),
    ("HUAWEI FreeBuds 5 Pro", "assets/freebuds5pro.png"),
    ("FreeBuds 5 Pro", "assets/freebuds5pro.png"),
    ("huawei freebuds 5 pro (r)", "assets/freebuds5pro.png"),
    ("HUAWEI FreeBuds Pro 5", "assets/freebuds5pro.png"),
    ("HUAWEI FreeBuds Pro 4", None),
    ("OPPO Enco X4 Ultra", None),
    ("OPPO Enco X3", None),
    ("HUAWEI FreeClip 2", "assets/freeclip2.png"),
    ("vivo TWS 5", "assets/vivo_tws5.png"),   # v3.43 起 vivo 换 TWS 5 产品图
    ("", None),
    (None, None),
]
for name, want in CASES:
    got = PF(name or "")
    check(got == want, f"{name!r} → {want}", f"got={got}")

print()
print("== 4. 图片资源 ==")
for rel in ("assets/oppo_enco_x4.png", "assets/freebuds5pro.png"):
    path = os.path.join(ROOT, rel)
    check(os.path.isfile(path), f"{rel} 存在")
    im = Image.open(path).convert("RGBA")
    check(im.size == (512, 512), f"{rel} 512x512", str(im.size))
    alpha = im.getchannel("A")
    lo, hi = alpha.getextrema()
    check(lo == 0 and hi == 255, f"{rel} 有透明底", f"{lo}~{hi}")
    px = im.load()
    w, h = im.size
    check(px[0, 0][3] == 0 and px[w - 1, h - 1][3] == 0,
          f"{rel} 四角透明")
    cover = sum(1 for y in range(0, h, 8) for x in range(0, w, 8)
                if px[x, y][3] > 8) / (len(range(0, h, 8)) * len(range(0, w, 8)))
    check(0.25 < cover < 0.9, f"{rel} 主体占比合理", f"{cover:.0%}")

print()
print("== 5. 面板接线 ==")
win2, _ = make_window()
win2._apply_device_photo("OPPO Enco X4")
check(win2.head_glyph._image_rel == "assets/oppo_enco_x4.png",
      "顶部图切到 OPPO", str(win2.head_glyph._image_rel))
check(win2.disconnect_photo._image_rel == "assets/oppo_enco_x4.png",
      "断开页大图同步切到 OPPO", str(win2.disconnect_photo._image_rel))
check(not win2.head_glyph._pm.isNull(), "OPPO 图能加载出 pixmap")

win2._apply_device_photo("HUAWEI FreeBuds 5 Pro")
check(win2.head_glyph._image_rel == "assets/freebuds5pro.png",
      "顶部图切到 FreeBuds 5 Pro", str(win2.head_glyph._image_rel))
check(not win2.head_glyph._pm.isNull(), "FreeBuds 图能加载出 pixmap")

win2._apply_device_photo("HUAWEI FreeBuds Pro 4")
check(win2.head_glyph._image_rel is None, "相邻型号回落默认图（不套错图）",
      str(win2.head_glyph._image_rel))

win2._apply_device_photo("vivo TWS 5")
check(win2.head_glyph._image_rel == "assets/vivo_tws5.png",
      "vivo 型号换 TWS 5 图（v3.43 起；v3.41 时是默认图）",
      str(win2.head_glyph._image_rel))

print()
print("== 6. 打包配置 ==")
spec = read("VivoPodsCC.spec")
check("assets/oppo_enco_x4.png" in spec, "spec 收集 OPPO 图")
check("assets/freebuds5pro.png" in spec, "spec 收集 FreeBuds 图")
check('resource_path' in read("ui/widgets.py"), "图片走 resource_path（exe 可解包）")

print()
if FAILED:
    print(f"{FAILED}/{TOTAL} 项失败")
    sys.exit(1)
print(f"全部通过（{TOTAL} 项，v3.41 菜单清理 + 实拍图 + 版本回退）")
