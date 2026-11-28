# -*- coding: utf-8 -*-
"""Рисунки программы: иконка приложения и пиктограммы. Рисуются кодом (Pillow), файлов не нужно."""
from PIL import Image, ImageDraw

GREEN_TOP = (22, 101, 52)
GREEN_BOTTOM = (5, 46, 22)
ACCENT = (74, 222, 128)


def _canvas(n):
    return Image.new("RGBA", (n, n), (0, 0, 0, 0))


def app_icon(size=256):
    """Иконка: диск с часами на тёмно-зелёном фоне."""
    N = 1024
    im = _canvas(N)
    g = Image.new("RGBA", (N, N))
    d = ImageDraw.Draw(g)
    for y in range(N):
        t = y / N
        d.line([(0, y), (N, y)], fill=tuple(int(GREEN_TOP[i] * (1 - t) + GREEN_BOTTOM[i] * t) for i in range(3)) + (255,))
    m = Image.new("L", (N, N), 0)
    ImageDraw.Draw(m).rounded_rectangle([40, 40, N - 40, N - 40], radius=210, fill=255)
    im.paste(g, (0, 0), m)
    d = ImageDraw.Draw(im)
    W = (255, 255, 255, 255)
    d.rounded_rectangle([190, 320, 834, 640], radius=64, fill=W)
    d.line([(235, 515), (790, 515)], fill=(187, 247, 208, 255), width=14)
    d.ellipse([275, 555, 320, 600], fill=(34, 197, 94, 255))
    d.ellipse([345, 555, 390, 600], fill=(134, 239, 172, 255))
    cx, cy, r = 700, 700, 190
    d.ellipse([cx - r - 26, cy - r - 26, cx + r + 26, cy + r + 26], fill=GREEN_BOTTOM + (255,))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ACCENT + (255,))
    d.line([(cx, cy), (cx, cy - 118)], fill=GREEN_BOTTOM + (255,), width=36)
    d.line([(cx, cy), (cx + 92, cy + 42)], fill=GREEN_BOTTOM + (255,), width=36)
    d.ellipse([cx - 26, cy - 26, cx + 26, cy + 26], fill=GREEN_BOTTOM + (255,))
    return im.resize((size, size), Image.LANCZOS)


STATUS_COLORS = {"ok": (34, 197, 94), "busy": (250, 204, 21), "error": (239, 68, 68)}


def tray_icon(status="ok", size=64):
    """Иконка для трея с цветной точкой: ok — зелёная, busy — жёлтая, error — красная."""
    im = app_icon(size * 4)
    d = ImageDraw.Draw(im)
    n = size * 4
    r = n * 0.2
    cx, cy = n - r - n * 0.02, n - r - n * 0.02
    d.ellipse([cx - r - n * 0.04, cy - r - n * 0.04, cx + r + n * 0.04, cy + r + n * 0.04], fill=(255, 255, 255, 255))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=STATUS_COLORS.get(status, STATUS_COLORS["ok"]) + (255,))
    return im.resize((size, size), Image.LANCZOS)


def save_ico(path):
    app_icon(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def glyph(name, size=20, color=(255, 255, 255)):
    """Простые пиктограммы для разделов и кнопок."""
    k = 8
    N = size * k
    im = _canvas(N)
    d = ImageDraw.Draw(im)
    c = tuple(color) + (255,)
    w = max(2, N // 11)
    u = N / 20.0

    def R(a, b, cc, dd):
        return [a * u, b * u, cc * u, dd * u]

    if name == "folder":
        d.rounded_rectangle(R(2, 4, 9, 8), radius=u, fill=c)
        d.rounded_rectangle(R(2, 6, 18, 16), radius=1.5 * u, fill=c)
    elif name == "block":
        d.ellipse(R(2.5, 2.5, 17.5, 17.5), outline=c, width=w)
        d.line([(5.5 * u, 14.5 * u), (14.5 * u, 5.5 * u)], fill=c, width=w)
    elif name == "drive":
        d.rounded_rectangle(R(2, 5, 18, 15), radius=2 * u, outline=c, width=w)
        d.ellipse(R(12.5, 9, 14.5, 11), fill=c)
        d.line([(4.5 * u, 10 * u), (10 * u, 10 * u)], fill=c, width=w)
    elif name == "box":
        d.rounded_rectangle(R(2, 3, 18, 7.5), radius=u, fill=c)
        d.rounded_rectangle(R(3.5, 8.5, 16.5, 17), radius=u, outline=c, width=w)
        d.line([(8 * u, 11.5 * u), (12 * u, 11.5 * u)], fill=c, width=w)
    elif name == "send":
        d.polygon([(2 * u, 9 * u), (18 * u, 2 * u), (11 * u, 18 * u), (9 * u, 11 * u)], fill=c)
    elif name == "play":
        d.polygon([(5 * u, 3 * u), (17 * u, 10 * u), (5 * u, 17 * u)], fill=c)
    elif name == "stop":
        d.rounded_rectangle(R(4, 4, 16, 16), radius=1.5 * u, fill=c)
    elif name == "save":
        d.rounded_rectangle(R(3, 3, 17, 17), radius=1.5 * u, outline=c, width=w)
        d.rectangle(R(6, 3, 13, 8), fill=c)
        d.rounded_rectangle(R(6, 11, 14, 17), radius=u, fill=c)
    elif name == "log":
        for y in (5, 10, 15):
            d.line([(3 * u, y * u), (17 * u, y * u)], fill=c, width=w)
    elif name == "plus":
        d.line([(10 * u, 3 * u), (10 * u, 17 * u)], fill=c, width=w + 1)
        d.line([(3 * u, 10 * u), (17 * u, 10 * u)], fill=c, width=w + 1)
    elif name == "minus":
        d.line([(3 * u, 10 * u), (17 * u, 10 * u)], fill=c, width=w + 1)
    elif name == "clock":
        d.ellipse(R(2.5, 2.5, 17.5, 17.5), outline=c, width=w)
        d.line([(10 * u, 10 * u), (10 * u, 5.5 * u)], fill=c, width=w)
        d.line([(10 * u, 10 * u), (13.5 * u, 12 * u)], fill=c, width=w)
    elif name == "refresh":
        d.arc(R(3, 3, 17, 17), 40, 320, fill=c, width=w)
        d.polygon([(14 * u, 1.5 * u), (18.5 * u, 5.5 * u), (13 * u, 7.5 * u)], fill=c)
    elif name == "lock":
        d.rounded_rectangle(R(4, 9, 16, 18), radius=1.5 * u, fill=c)
        d.arc(R(6.5, 3, 13.5, 13), 180, 360, fill=c, width=w)
        d.line([(6.5 * u, 8 * u), (6.5 * u, 10 * u)], fill=c, width=w)
        d.line([(13.5 * u, 8 * u), (13.5 * u, 10 * u)], fill=c, width=w)
    elif name == "check":
        d.line([(3.5 * u, 10.5 * u), (8 * u, 15 * u), (16.5 * u, 5 * u)], fill=c, width=w + 1, joint="curve")
    return im.resize((size, size), Image.LANCZOS)
