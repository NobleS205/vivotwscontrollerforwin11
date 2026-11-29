"""
v3.43 验证：vivo 耳机改用 TWS 5 官方产品图（白底）。

需求原文：
  「第一个是 vivo TWS 5 的耳机图标，识别到是 vivo 耳机就用这个图标替换掉
    之前的 vivo 图标，我需要除了图标之外的底色是白色的」

本脚本覆盖：
  1. 资源：尺寸 / 四角纯白 / 通体无透明像素（白底不是透明底）/
     产品居中 / 内容占比
  2. 型号识别：vivo 全系命中（含连写、Hi-Fi 后缀、演示与左右耳后缀），
     iQOO 不套用，OPPO / 华为老映射不回归，未收录品牌仍返回 None
  3. UI 接线：连上 vivo 后顶部头像与断开页大图同步换成新图；换台设备不残留
  4. 打包：spec 收集了新图（否则 exe 里加载不到）
  5. 版本号三处一致

运行：python3 tests/verify_v343.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import appmeta  # noqa: E402
from ui.flyout import FlyoutWindow  # noqa: E402

TOTAL = 0
FAILED = 0


def check(cond, desc: str, extra: str = "") -> None:
    global TOTAL, FAILED
    TOTAL += 1
    print(("[PASS] " if cond else "[FAIL] ") + desc + (f"  ({extra})" if extra else ""))
    if not cond:
        FAILED += 1


def read(name: str) -> str:
    with open(os.path.join(ROOT, name), "r", encoding="utf-8") as f:
        return f.read()


app = QApplication.instance() or QApplication(sys.argv)
INI = os.path.join(tempfile.gettempdir(), "v343_settings.ini")


def wait(sec: float = 0.8) -> None:
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


PHOTO = "assets/vivo_tws5.png"
ABS = os.path.join(ROOT, PHOTO)

# --------------------------------------------------------------------- #
print("== 1. 资源：白底、居中、不裁切 ==")
check(os.path.isfile(ABS), f"{PHOTO} 存在")

img = QImage(ABS)
check(not img.isNull(), "图片能解码", f"{img.width()}x{img.height()}")
check((img.width(), img.height()) == (512, 512), "512×512 正方形",
      f"{img.width()}x{img.height()}")
check(img.hasAlphaChannel(), "带 alpha 通道（四角由控件裁圆角）")

# v3.44 起改成透明底：背景不再填白，只留耳机本体
w, h = img.width(), img.height()
rgba = img.convertToFormat(QImage.Format_RGBA8888)
transparent = 0
opaque = 0
minx, miny, maxx, maxy = w, h, -1, -1
for y in range(h):
    for x in range(w):
        v = rgba.pixel(x, y)
        a = (v >> 24) & 0xFF
        if a < 10:
            transparent += 1
        elif a >= 200:
            opaque += 1
        if a >= 10:
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y

check(transparent / float(w * h) > 0.50, "背景是透明的（不再铺白底）",
      f"透明 {transparent / (w * h):.1%}")
corners = [rgba.pixel(0, 0), rgba.pixel(w - 1, 0), rgba.pixel(0, h - 1),
           rgba.pixel(w - 1, h - 1)]
check(all(((c >> 24) & 0xFF) == 0 for c in corners), "四角完全透明",
      " ".join(str((c >> 24) & 0xFF) for c in corners))
check(opaque / float(w * h) > 0.20, "耳机本体是实心不透明的",
      f"不透明 {opaque / (w * h):.1%}")
# 预乘缩放：半透明边缘不能发黑（黑边会让白耳机像描了一圈脏边）
dark_edge = 0
semi = 0
for i in range(0, w * h, 7):
    v = rgba.pixel(i % w, i // w)
    a = (v >> 24) & 0xFF
    if 40 < a < 200:
        semi += 1
        if max((v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF) < 40:
            dark_edge += 1
check(semi == 0 or dark_edge / float(semi) < 0.02, "边缘没有任何黑晕",
      f"{dark_edge}/{semi} 个半透明像素偏黑")

bw, bh = maxx - minx + 1, maxy - miny + 1
check((maxx >= 0 and maxy >= 0), "找得到耳机本体",
      f"bbox=({minx},{miny})-({maxx},{maxy})")
check(abs((minx + maxx) / 2.0 - w / 2.0) <= 2.0, "左右居中（误差 ≤2px）",
      f"中心 x={(minx + maxx) / 2.0:.1f} / {w / 2.0}")
shift = (miny + maxy) / 2.0 - h / 2.0
check(abs(shift) <= 2.0, "产品上下居中（误差 ≤2px）",
      f"中心 y={(miny + maxy) / 2.0:.1f} / {h / 2.0}（偏移 {shift:+.1f}px）")
check(0.82 <= bh / float(h) <= 0.94, "内容高度占 82%~94%（不顶格也不缩成小点）",
      f"{bh / float(h):.1%}")
check(bw < w and bh < h, "四周留白，产品没有被裁切",
      f"内容 {bw}x{bh} < 画框 {w}x{h}")

# --------------------------------------------------------------------- #
print()
print("== 2. 型号识别：vivo / iQOO 全系命中，其它品牌不受影响 ==")
PF = FlyoutWindow.photo_for

hit = [
    ("vivo TWS 5", "标准写法"),
    ("vivo TWS5", "连写（型号表拆词 / 品牌回落都能兜住）"),
    ("vivo TWS 5 Hi-Fi", "带配置后缀"),
    ("vivo TWS 5（演示）", "演示后缀"),
    ("vivo TWS 5 (L)", "左耳后缀"),
    ("vivo TWS 5 (R)", "右耳后缀"),
    ("vivo TWS 3 Pro", "上一代（vivo 品牌图兜底）"),
    ("vivo TWS Air2", "Air 线"),
    ("vivo Headphones", "头戴线"),
    ("VIVO TWS 5", "全大写"),
    ("iQOO TWS 5", "iQOO 与 vivo 同图"),
    ("iQOO TWS 5e", "iQOO 小改款"),
    ("iQOO TWS 1e", "iQOO 上代"),
    ("iQOO 头戴电竞耳机", "iQOO 头戴"),
    ("IQOO TWS 5", "iQOO 全大写"),
]
for name, why in hit:
    check(PF(name) == PHOTO, f"{name} → TWS 5 图（{why}）", str(PF(name)))

miss = [
    ("Xiaomi Buds 5", "未收录品牌"),
    ("HUAWEI FreeBuds 7", "未适配型号"),
    ("", "空名字"),
    ("forvivo X1", "含 vivo 子串但不是 vivo / iQOO 设备"),
    ("iQOOphone X1", "连写品牌名不算独立词"),
]
for name, why in miss:
    check(PF(name) is None, f"{name!r} → 默认图（{why}）", str(PF(name)))

# 老映射不回归：v3.41 的严格语义（相邻型号不套图）
check(PF("OPPO Enco X4") == "assets/oppo_enco_x4.png", "OPPO Enco X4 仍用自己的图")
check(PF("OPPO Enco X4 Ultra") is None, "X4 Ultra 不被当成 X4（v3.41 语义保持）",
      str(PF("OPPO Enco X4 Ultra")))
check(PF("HUAWEI FreeBuds Pro 5") == "assets/freebuds5pro.png", "华为 Pro 5 图不变")
check(PF("HUAWEI FreeClip 2") == "assets/freeclip2.png", "FreeClip 2 图不变")

# --------------------------------------------------------------------- #
print()
print("== 3. UI 接线：连上就换图，换台不残留 ==")
from vivo.controller import EarbudController, DeviceInfo  # noqa: E402
from vivo.demo_transport import DemoTransport  # noqa: E402

s = QSettings(INI, QSettings.IniFormat)
s.setValue("dark", True)
s.setValue("collapsed", False)
ctrl = EarbudController()
win = FlyoutWindow(ctrl, s)
win.resize(372, 540)
win.show()
wait(0.3)
check(win.head_glyph._image_rel is None, "未连接时用默认耳机图",
      str(win.head_glyph._image_rel))

ctrl._start(DemoTransport(), DeviceInfo("vivo TWS 5", "DEMO:00:00"))
wait(1.4)
check(win.head_glyph._image_rel == PHOTO, "连上 vivo TWS 5 → 顶部头像换图",
      str(win.head_glyph._image_rel))
check(win.disconnect_photo._image_rel == PHOTO, "断开页大图同步换图",
      str(win.disconnect_photo._image_rel))
check(win.head_glyph._pm is not None and not win.head_glyph._pm.isNull(),
      "头像位图真的加载出来了（不是空白）")

# 换一台 iQOO 的：同一张图（用户要求 iQOO、vivo 都用）
win.ctrl._start(DemoTransport(), DeviceInfo("iQOO TWS 5", "DEMO:00:02"))
wait(1.4)
check(win.head_glyph._image_rel == PHOTO, "iQOO 耳机也用 TWS 5 图",
      str(win.head_glyph._image_rel))

# 换一台非 vivo 的：图必须跟着换回去，不能残留上一台
win.ctrl._start(DemoTransport(), DeviceInfo("OPPO Enco X4", "DEMO:00:01"))
wait(1.4)
check(win.head_glyph._image_rel == "assets/oppo_enco_x4.png",
      "换成 OPPO 后不残留 vivo 图", str(win.head_glyph._image_rel))

# --------------------------------------------------------------------- #
print()
print("== 4. 打包：spec 必须收新图 ==")
spec = read("VivoPodsCC.spec")
check('"assets/vivo_tws5.png", "assets"' in spec,
      "spec datas 收集了 vivo_tws5.png（否则 exe 里加载不到）")
check('"assets/vivo_tws5_light.png", "assets"' in spec,
      "spec 也收集了浅色主题版")

# --------------------------------------------------------------------- #
print()
print("== 5. 版本号三处一致 ==")
check(appmeta.APP_VERSION == "11.46.41", "appmeta 显示版本 11.46.41",
      appmeta.APP_VERSION)
check(appmeta.version_text() == "软件版本 V11.46.41", "关于页文案一致")
vt = read("VERSION.txt")
check("V11.46.41" in vt, "VERSION.txt 显示版本")
check("v3.50" in vt, "VERSION.txt 包标记 v3.50")
readme = read("README.md")
check("### v3.43" in readme.split("### v3.42")[0], "README 顶部有 v3.43 条目")
check("TWS 5 官方产品图" in readme.split("### v3.42")[0], "README 写明换图")

win.close()
print()
if FAILED:
    print(f"{FAILED} 项失败（共 {TOTAL} 项）")
    sys.exit(1)
print(f"全部通过（{TOTAL} 项）")
