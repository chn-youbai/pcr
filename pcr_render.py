# -*- coding: utf-8 -*-
"""PCR 原理与 3 轮扩增动态推演 —— 1920x1080 / 30fps 渲染器 (pycairo)。
用法:
  python3 pcr_render.py test 3 20 40 ...   # 渲染指定秒数的预览 PNG
  python3 pcr_render.py full               # 渲染完整视频
"""
import math, os, sys, re, json, subprocess, random, wave
import cairo
import numpy as np
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pcr_segs import SEGS

W, H, FPS = 1920, 1080, 30
FONT = "Noto Sans CJK SC"
HERE = os.path.dirname(os.path.abspath(__file__))


# ───────────────────────── 基础工具 ─────────────────────────
def hexc(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


C = dict(
    bg1=hexc('#09101F'), bg2=hexc('#14223F'), white=(1, 1, 1), text=hexc('#E6EDF7'), dim=hexc('#8FA3C0'),
    plus_o=hexc('#3B82F6'), minus_o=hexc('#14B8A6'), plus_n=hexc('#FB923C'), minus_n=hexc('#F472B6'),
    F=hexc('#FACC15'), R=hexc('#A855F7'), taq=hexc('#22C55E'),
    hot=hexc('#EF4444'), cool=hexc('#38BDF8'), ext=hexc('#22C55E'), gold=hexc('#FFD54A'))


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def lerp(a, b, t):
    return a + (b - a) * t


def ease(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


def ease_out(t):
    t = clamp(t)
    return 1 - (1 - t) ** 3


def mix(c1, c2, t):
    return tuple(lerp(a, b, t) for a, b in zip(c1, c2))


def set_font(ctx, size, bold=False):
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)


def text(ctx, s, x, y, size=32, color=(1, 1, 1), a=1.0, bold=False, align='l'):
    set_font(ctx, size, bold)
    adv = ctx.text_extents(s).x_advance
    if align == 'c':
        x -= adv / 2
    elif align == 'r':
        x -= adv
    ctx.set_source_rgba(*color, a)
    ctx.move_to(x, y)
    ctx.show_text(s)
    ctx.new_path()
    return adv


def text_w(ctx, s, size, bold=False):
    set_font(ctx, size, bold)
    return ctx.text_extents(s).x_advance


def wrap(ctx, s, size, maxw, bold=False):
    set_font(ctx, size, bold)
    toks = re.findall(r"[A-Za-z0-9_'’\-\.\+\(\)/%°:]+|\s|.", s)
    lines, cur = [], ""
    for tk in toks:
        if cur and ctx.text_extents(cur + tk).x_advance > maxw:
            lines.append(cur.rstrip())
            cur = tk.lstrip()
        else:
            cur += tk
    if cur.strip():
        lines.append(cur.rstrip())
    return lines


def rrect(ctx, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def card(ctx, x, y, w, h, fill=(1, 1, 1), fa=0.06, border=None, ba=0.3, r=22, bw=2):
    rrect(ctx, x, y, w, h, r)
    ctx.set_source_rgba(*fill, fa)
    if border is not None:
        ctx.fill_preserve()
        ctx.set_source_rgba(*border, ba)
        ctx.set_line_width(bw)
        ctx.stroke()
    else:
        ctx.fill()


_BG = None
_BOKEH = None


def get_bg():
    global _BG, _BOKEH
    if _BG is None:
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        c = cairo.Context(s)
        g = cairo.LinearGradient(0, 0, W, H)
        g.add_color_stop_rgb(0, *C['bg1'])
        g.add_color_stop_rgb(1, *C['bg2'])
        c.set_source(g)
        c.paint()
        rg = cairo.RadialGradient(W * 0.5, H * 0.45, 200, W * 0.5, H * 0.5, 1300)
        rg.add_color_stop_rgba(0, 0.2, 0.35, 0.7, 0.10)
        rg.add_color_stop_rgba(1, 0, 0, 0, 0.35)
        c.set_source(rg)
        c.paint()
        _BG = s
        rnd = random.Random(7)
        _BOKEH = [(rnd.random() * W, rnd.random() * H, rnd.uniform(14, 60), rnd.random(), rnd.uniform(0.01, 0.04)) for _ in range(22)]
    return _BG


def draw_bg(ctx, t):
    ctx.set_source_surface(get_bg(), 0, 0)
    ctx.paint()
    for (x, y, r, ph, sp) in _BOKEH:
        yy = (y - t * 14 * (0.4 + ph)) % (H + 120) - 60
        xx = x + math.sin(t * 0.3 + ph * 6) * 20
        ctx.arc(xx, yy, r, 0, 2 * math.pi)
        ctx.set_source_rgba(0.5, 0.7, 1.0, 0.04 + sp)
        ctx.fill()


def header(ctx, title, sub=None):
    ctx.rectangle(70, 44, 9, 56)
    ctx.set_source_rgba(*C['cool'], 1)
    ctx.fill()
    text(ctx, title, 100, 88, 50, C['white'], bold=True)
    if sub:
        text(ctx, sub, 100 + text_w(ctx, title, 50, True) + 28, 86, 28, C['dim'])


# ───────────────────────── 时间线 ─────────────────────────
def build_timeline():
    p = os.path.join(HERE, 'audio_durs.json')
    durs = json.load(open(p)) if os.path.exists(p) else {}
    t = 0.0
    for sg in SEGS:
        ad = durs.get(sg['id'], 0.0)
        d = max(sg['min'], ad + 1.2) if ad else sg['min']
        sg['t0'], sg['dur'], sg['adur'] = t, d, ad
        t += d
        # 字幕分句
        pieces = re.split(r'(?<=[，。；：！？])', sg['disp'])
        pieces = [x for x in pieces if x.strip()]
        merged, cur = [], ""
        for pc in pieces:
            if cur and len(cur) + len(pc) > 27:
                merged.append(cur)
                cur = pc
            else:
                cur += pc
        if cur:
            merged.append(cur)
        span = (ad if ad else d * 0.88)
        tot = sum(len(m) for m in merged)
        acc, subs = 0.0, []
        for m in merged:
            a = 0.3 + span * acc / tot
            acc += len(m)
            b = 0.3 + span * acc / tot
            subs.append((a, b + (0.25 if m is merged[-1] else 0), m.strip().rstrip('，。；：').replace('，', ' ')))
        sg['subs'] = subs
    return t


TOTAL = build_timeline()
NFRAMES = int(math.ceil(TOTAL * FPS)) + 15


def seg_at(t):
    for i, sg in enumerate(SEGS):
        if sg['t0'] <= t < sg['t0'] + sg['dur']:
            return i, sg
    return len(SEGS) - 1, SEGS[-1]


# ───────────────────────── PCR 模拟数据 ─────────────────────────
def mk_strand(s, x0, x1, new=False):
    prim = None
    if new:
        prim = (25, 33) if s == '+' else (67, 75)
    return dict(s=s, x0=x0, x1=x1, new=new, prim=prim)


def is_exact(st):
    return st['x0'] == 25 and st['x1'] == 75


def n_exact(dups):
    return sum(1 for P, M in dups if is_exact(P) and is_exact(M))


def build_cycles():
    dups = [(mk_strand('+', 0, 100), mk_strand('-', 0, 100))]
    cycles = []
    for c in range(3):
        slots, outs = [], []
        for (P, M) in dups:
            for tpl in (P, M):
                if tpl['s'] == '+':
                    new = mk_strand('-', tpl['x0'], 75, True)
                    outs.append((tpl, new))
                else:
                    new = mk_strand('+', 25, tpl['x1'], True)
                    outs.append((new, tpl))
                slots.append(dict(tpl=tpl, new=new))
        cycles.append(dict(din=dups, slots=slots, dout=outs))
        dups = outs
    return cycles


CYCLES = build_cycles()
assert [len(c['dout']) for c in CYCLES] == [2, 4, 8]
assert [n_exact(c['dout']) for c in CYCLES] == [0, 0, 2], [n_exact(c['dout']) for c in CYCLES]

PHN = {'D': '变性', 'A': '退火', 'E': '延伸'}
PHC = {'D': C['hot'], 'A': C['cool'], 'E': C['ext']}
PHT = {'D': 95, 'A': 57, 'E': 72}
PHTXT = {'D': '95 °C', 'A': '55–60 °C', 'E': '72 °C'}
PHEN = {'D': 'Denaturation', 'A': 'Annealing', 'E': 'Extension'}

DESC = {
    'D': ["高温使碱基对间的氢键断裂", "双链 DNA 解开成两条单链", "每条单链都将作为模板"],
    'A': ["温度降到 55–60 °C", "引物按碱基互补配对", "结合到目标区域的两端"],
    'E': ["Taq 酶从引物 3' 端起", "沿 5'→3' 方向添加 dNTP", "合成与模板互补的新链"],
}
NOTE = {
    (0, 'D'): ["1 个 DNA → 2 条模板单链"],
    (0, 'A'): ["引物 F、R 分别结合两条链"],
    (0, 'E'): ["新链 3' 端无固定终点", "→ 得到长度不一的长链"],
    (1, 'D'): ["2 个 DNA → 4 条单链"],
    (1, 'A'): ["新链也作模板：延伸只到", "模板末端 → 长度恰为目标区"],
    (1, 'E'): ["金色：首次出现目标长度单链"],
    (2, 'D'): ["4 个 DNA → 8 条单链", "其中 2 条为目标长度"],
    (2, 'A'): ["8 条模板链全部结合引物"],
    (2, 'E'): ["2 个 DNA 的两条链均为目标长度", "2^3 − 2×3 = 2"],
}

# ───────────────────────── 绘图原语 ─────────────────────────
SX0, SSC, YMID = 110.0, 11.5, 470.0


def xp_(u):
    return SX0 + u * SSC


def lay(m):
    sp = min(125.0, 600.0 / m)
    g = clamp(sp * 0.42, 22, 44)
    return sp, g


def row_y(s, m, sign):
    sp, g = lay(m)
    c = YMID + (s - (m - 1) / 2.0) * sp
    return c - g / 2 if sign == '+' else c + g / 2


def lw_of(m):
    return clamp(lay(m)[1] * 0.3, 7, 12)


def scol(st):
    if st['s'] == '+':
        return C['plus_n'] if st['new'] else C['plus_o']
    return C['minus_n'] if st['new'] else C['minus_o']


def pcol(st):
    return C['F'] if st['s'] == '+' else C['R']


def draw_strand(ctx, u0, u1, y, sign, col, lw, alpha=1.0, prim=None, primcol=None,
                labels=False, glow=0.0, X0=SX0, SC=SSC):
    x0, x1 = X0 + u0 * SC, X0 + u1 * SC
    if x1 - x0 < 2:
        return
    ah = lw * 1.5
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    if sign == '+':
        la, lb = x0 + lw / 2, x1 - ah
    else:
        la, lb = x0 + ah, x1 - lw / 2
    if lb < la:
        lb = la
    if glow > 0.01:
        ctx.set_line_width(lw + 14)
        ctx.set_source_rgba(*C['gold'], 0.30 * glow * alpha)
        ctx.move_to(x0, y)
        ctx.line_to(x1, y)
        ctx.stroke()
    ctx.set_line_width(lw)
    ctx.set_source_rgba(*col, alpha)
    ctx.move_to(la, y)
    ctx.line_to(lb, y)
    ctx.stroke()
    arrow_col = col
    if prim and primcol:
        pa, pb = prim
        a, b = max(pa, u0), min(pb, u1)
        if b > a:
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            ctx.set_source_rgba(*primcol, alpha)
            ctx.set_line_width(lw)
            ctx.move_to(X0 + a * SC, y)
            ctx.line_to(X0 + b * SC, y)
            ctx.stroke()
        if (sign == '+' and u1 <= pb + 1e-6) or (sign == '-' and u0 >= pa - 1e-6):
            arrow_col = primcol
    ctx.set_source_rgba(*arrow_col, alpha)
    if sign == '+':
        ctx.move_to(x1, y)
        ctx.line_to(x1 - ah, y - lw * 0.95)
        ctx.line_to(x1 - ah, y + lw * 0.95)
    else:
        ctx.move_to(x0, y)
        ctx.line_to(x0 + ah, y - lw * 0.95)
        ctx.line_to(x0 + ah, y + lw * 0.95)
    ctx.close_path()
    ctx.fill()
    if labels:
        if sign == '+':
            text(ctx, "5'", x0 - 8, y + 6, 17, C['dim'], 0.9 * alpha, align='r')
            text(ctx, "3'", x1 + 8, y + 6, 17, C['dim'], 0.9 * alpha)
        else:
            text(ctx, "3'", x0 - 8, y + 6, 17, C['dim'], 0.9 * alpha, align='r')
            text(ctx, "5'", x1 + 8, y + 6, 17, C['dim'], 0.9 * alpha)


def draw_rungs(ctx, ua, ub, y1, y2, alpha, lw, step=1.8, X0=SX0, SC=SSC):
    if alpha < 0.02 or ub - ua < 0.5:
        return
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.set_source_rgba(0.85, 0.92, 1.0, 0.5 * alpha)
    ctx.set_line_width(2.2)
    u = ua + step / 2
    top, bot = min(y1, y2) + lw / 2, max(y1, y2) - lw / 2
    if bot <= top:
        return
    while u < ub:
        x = X0 + u * SC
        ctx.move_to(x, top)
        ctx.line_to(x, bot)
        u += step
    ctx.stroke()


def draw_taq(ctx, x, y, r, alpha=1.0, fdir=1, eyes=True):
    if alpha < 0.02:
        return
    g = cairo.RadialGradient(x - r * 0.35, y - r * 0.4, r * 0.1, x, y, r * 1.05)
    g.add_color_stop_rgba(0, 0.72, 0.98, 0.78, alpha)
    g.add_color_stop_rgba(1, 0.08, 0.60, 0.28, alpha)
    ctx.arc(x, y, r, 0, 2 * math.pi)
    ctx.set_source(g)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.75 * alpha)
    ctx.set_line_width(max(1.5, r * 0.07))
    ctx.stroke()
    if eyes and r >= 14:
        er = r * 0.2
        for dx in (-0.32, 0.32):
            ex, ey = x + dx * r + fdir * r * 0.08, y - r * 0.18
            ctx.arc(ex, ey, er, 0, 2 * math.pi)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.fill()
            ctx.arc(ex + fdir * er * 0.35, ey, er * 0.5, 0, 2 * math.pi)
            ctx.set_source_rgba(0.05, 0.1, 0.1, alpha)
            ctx.fill()
        ctx.arc(x + fdir * r * 0.1, y + r * 0.28, r * 0.22, 0.15 * math.pi, 0.85 * math.pi)
        ctx.set_source_rgba(0.05, 0.25, 0.1, alpha)
        ctx.set_line_width(max(1.5, r * 0.07))
        ctx.stroke()


def draw_helix(ctx, cx, cy, length, amp, phase, alpha=1.0, turns=4.5):
    k = 2 * math.pi * turns / length
    n = 46
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    for i in range(n + 1):
        x = -length / 2 + length * i / n
        s = math.sin(k * x + phase)
        ctx.set_source_rgba(0.85, 0.92, 1, 0.28 * alpha)
        ctx.set_line_width(3)
        ctx.move_to(cx + x, cy + amp * s)
        ctx.line_to(cx + x, cy - amp * s)
        ctx.stroke()
    segs = []
    N = 150
    for strand in (0, 1):
        sgn = 1 if strand == 0 else -1
        for i in range(N):
            xa = -length / 2 + length * i / N
            xb = -length / 2 + length * (i + 1) / N
            ya = sgn * amp * math.sin(k * xa + phase)
            yb = sgn * amp * math.sin(k * xb + phase)
            depth = sgn * math.cos(k * (xa + xb) / 2 + phase)
            segs.append((depth, strand, xa, ya, xb, yb))
    segs.sort(key=lambda s: s[0])
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for depth, strand, xa, ya, xb, yb in segs:
        col = C['plus_o'] if strand == 0 else C['minus_o']
        ctx.set_source_rgba(*mix(col, (1, 1, 1), 0.25 + 0.2 * depth), alpha * (0.6 + 0.4 * (depth + 1) / 2))
        ctx.set_line_width(9 + 4.5 * depth)
        ctx.move_to(cx + xa, cy + ya)
        ctx.line_to(cx + xb, cy + yb)
        ctx.stroke()


def draw_thermo(ctx, x, y, h, temp):
    tw = 24
    rrect(ctx, x - tw / 2, y, tw, h, tw / 2)
    ctx.set_source_rgba(1, 1, 1, 0.10)
    ctx.fill_preserve()
    ctx.set_source_rgba(1, 1, 1, 0.45)
    ctx.set_line_width(2)
    ctx.stroke()
    frac = clamp((temp - 25) / 75.0)
    col = mix(C['cool'], C['hot'], frac)
    fh = (h - 12) * frac + 12
    rrect(ctx, x - tw / 2 + 5, y + h - 5 - fh, tw - 10, fh, (tw - 10) / 2)
    ctx.set_source_rgba(*col, 1)
    ctx.fill()
    ctx.arc(x, y + h + 16, 22, 0, 2 * math.pi)
    ctx.set_source_rgba(*col, 1)
    ctx.fill()
    for T in (57, 72, 95):
        yy = y + h - 5 - (h - 12) * (T - 25) / 75.0
        ctx.set_source_rgba(1, 1, 1, 0.5)
        ctx.set_line_width(2)
        ctx.move_to(x - tw / 2 - 8, yy)
        ctx.line_to(x - tw / 2, yy)
        ctx.stroke()
        text(ctx, str(T), x - tw / 2 - 12, yy + 5, 15, C['dim'], align='r')


# ───────────────────────── 温度曲线 ─────────────────────────
def temp_at(xp, seq):
    k = int(min(len(seq) - 1, max(0, math.floor(xp))))
    loc = xp - k
    prev = seq[k - 1] if k > 0 else 30
    return prev + (seq[k] - prev) * ease(loc / 0.25)


def draw_graph(ctx, x, y, w, h, seq, xp, big=False):
    nph = len(seq)
    card(ctx, x, y, w, h, fa=0.04, border=C['white'], ba=0.12, r=18, bw=1.5)
    pl, pr = x + 78, x + w - 24
    pt, pb = y + (88 if big else 66), y + h - (22 if big else 16)
    cw = (pr - pl) / nph
    fs = 26 if big else 20

    def PY(T):
        return pb - (T - 25) / 75.0 * (pb - pt)

    cur = int(min(xp, nph - 1e-9)) if xp is not None else -1
    for k in range(nph):
        ph = 'DAE'[k % 3]
        ctx.rectangle(pl + k * cw, pt - 4, cw, pb - pt + 4)
        ctx.set_source_rgba(*PHC[ph], 0.24 if k == cur else 0.07)
        ctx.fill()
        text(ctx, f"{PHN[ph]} {PHT[ph] if ph != 'A' else '55–60'}°C", pl + (k + 0.5) * cw, pt - 8, fs, PHC[ph], 1.0 if k == cur else 0.65, bold=(k == cur), align='c')
        if k % 3 == 0 and nph > 3:
            text(ctx, f"第 {k // 3 + 1} 轮", pl + (k + 1.5) * cw, y + 27, 22, C['white'], 0.9, bold=True, align='c')
            ctx.set_source_rgba(1, 1, 1, 0.35)
            ctx.set_line_width(2)
            ctx.move_to(pl + k * cw + 8, y + 35)
            ctx.line_to(pl + (k + 3) * cw - 8, y + 35)
            ctx.stroke()
    ctx.set_dash([6, 7])
    for T in (57, 72, 95):
        ctx.set_source_rgba(1, 1, 1, 0.15)
        ctx.set_line_width(1.5)
        ctx.move_to(pl, PY(T))
        ctx.line_to(pr, PY(T))
        ctx.stroke()
        text(ctx, f"{T}°C", pl - 10, PY(T) + 6, 18 if not big else 22, C['dim'], align='r')
    ctx.set_dash([])
    N = 360

    def pts(a, b):
        out = []
        n = max(2, int(N * (b - a) / nph))
        for i in range(n + 1):
            q = a + (b - a) * i / n
            out.append((pl + q / nph * (pr - pl), PY(temp_at(q, seq))))
        return out

    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    full = pts(0, nph)
    ctx.set_source_rgba(1, 1, 1, 0.30)
    ctx.set_line_width(4)
    ctx.move_to(*full[0])
    for p_ in full[1:]:
        ctx.line_to(*p_)
    ctx.stroke()
    if xp is not None and xp > 0.001:
        part = pts(0, min(xp, nph))
        for wd, al in ((12, 0.18), (5, 1.0)):
            ctx.set_source_rgba(*C['gold'], al)
            ctx.set_line_width(wd)
            ctx.move_to(*part[0])
            for p_ in part[1:]:
                ctx.line_to(*p_)
            ctx.stroke()
        mx, my = part[-1]
        ctx.arc(mx, my, 11, 0, 2 * math.pi)
        ctx.set_source_rgba(*C['gold'], 0.35)
        ctx.fill()
        ctx.arc(mx, my, 6.5, 0, 2 * math.pi)
        ctx.set_source_rgba(1, 1, 1, 1)
        ctx.fill()


# ───────────────────────── 字幕 / 转场 ─────────────────────────
def draw_sub(ctx, t, seg):
    lt = t - seg['t0']
    for (a, b, s) in seg['subs']:
        if a <= lt < b:
            al = min(clamp((lt - a) / 0.15), clamp((b - lt) / 0.1))
            tw = text_w(ctx, s, 38)
            rrect(ctx, W / 2 - tw / 2 - 36, 1000, tw + 72, 62, 16)
            ctx.set_source_rgba(0, 0, 0, 0.58 * al)
            ctx.fill()
            text(ctx, s, W / 2, 1044, 38, C['white'], al, align='c')
            break


# ───────────────────────── 场景：标题 ─────────────────────────
def scene_title(ctx, t, seg):
    lt = t - seg['t0']
    ctx.save()
    ctx.translate(1470, 560)
    ctx.rotate(-0.38)
    draw_helix(ctx, 0, 0, 1000, 140, lt * 1.6, alpha=ease(lt / 1.5), turns=3.4)
    ctx.restore()
    a1, a2, a3 = ease(lt / 1.0), ease((lt - 0.4) / 1.0), ease((lt - 0.9) / 1.0)
    rrect(ctx, 120 - (1 - a1) * 60, 300, 270, 52, 26)
    ctx.set_source_rgba(*C['cool'], 0.22 * a1)
    ctx.fill()
    text(ctx, "高清生物科普动画", 148 - (1 - a1) * 60, 337, 28, C['cool'], a1, bold=True)
    text(ctx, "PCR 原理", 112 - (1 - a2) * 80, 490, 140, C['white'], a2, bold=True)
    text(ctx, "与 3 轮扩增动态推演", 120 - (1 - a3) * 80, 590, 74, C['gold'], a3, bold=True)
    text(ctx, "Polymerase Chain Reaction  ·  聚合酶链式反应", 124 - (1 - a3) * 80, 670, 36, C['dim'], a3)


# ───────────────────────── 场景：什么是 PCR ─────────────────────────
def scene_intro(ctx, t, seg):
    lt, d = t - seg['t0'], seg['dur']
    header(ctx, "什么是 PCR？")
    items = [
        ("PCR = Polymerase Chain Reaction", "聚合酶链式反应 · 体外特异性扩增 DNA 的技术", C['cool']),
        ("1983 年由 Kary Mullis 发明", "1993 年获得诺贝尔化学奖", C['gold']),
        ("核心思想：模拟细胞内的 DNA 复制", "通过温度循环：变性 → 退火 → 延伸", C['ext']),
        ("应用：病原体检测 · 法医鉴定 · 基因克隆", "例如新冠核酸检测 (RT-PCR)、遗传病诊断", C['R']),
    ]
    for i, (a, b, col) in enumerate(items):
        st = 0.6 + i * (d * 0.17)
        al = ease((lt - st) / 0.7)
        y = 170 + i * 175 + (1 - al) * 40
        card(ctx, 100, y, 1010, 150, fa=0.07, border=col, ba=0.55 * al, r=22)
        ctx.arc(160, y + 75, 32, 0, 2 * math.pi)
        ctx.set_source_rgba(*col, 0.9 * al)
        ctx.fill()
        text(ctx, str(i + 1), 160, y + 88, 38, (0.05, 0.08, 0.15), al, bold=True, align='c')
        text(ctx, a, 220, y + 70, 36, C['white'], al, bold=True)
        text(ctx, b, 220, y + 116, 28, C['dim'], al)
    ctx.save()
    ctx.translate(1500, 330)
    ctx.rotate(-0.25)
    draw_helix(ctx, 0, 0, 620, 80, lt * 1.6, alpha=ease(lt / 1.2))
    ctx.restore()
    prog = ease((lt - 1.5) / max(1, d - 4.0))
    n = int(round(30 * prog))
    card(ctx, 1170, 520, 690, 340, fa=0.07, border=C['gold'], ba=0.4, r=24)
    text(ctx, "理论拷贝数（每轮翻倍）", 1515, 575, 30, C['dim'], align='c')
    text(ctx, f"{2 ** n:,}", 1515, 690, 80 if n < 28 else 70, C['gold'], bold=True, align='c')
    text(ctx, f"循环数 n = {n}", 1515, 750, 34, C['white'], align='c')
    rrect(ctx, 1210, 790, 610, 18, 9)
    ctx.set_source_rgba(1, 1, 1, 0.12)
    ctx.fill()
    if prog > 0:
        rrect(ctx, 1210, 790, 610 * prog, 18, 9)
        ctx.set_source_rgba(*C['gold'], 0.95)
        ctx.fill()
    text(ctx, "30 轮 ≈ 10 亿个拷贝", 1515, 840, 24, C['dim'], align='c')


# ───────────────────────── 场景：原料 ─────────────────────────
def icon_template(ctx, cx, cy, t):
    draw_helix(ctx, cx, cy, 250, 38, t * 1.6, turns=2.2)


def icon_primers(ctx, cx, cy, t):
    draw_strand(ctx, 0, 40, cy - 28, '+', C['F'], 12, X0=cx - 110, SC=5.5)
    draw_strand(ctx, 0, 40, cy + 28, '-', C['R'], 12, X0=cx - 110, SC=5.5)
    text(ctx, "F", cx - 128, cy - 22, 26, C['F'], bold=True, align='r')
    text(ctx, "R", cx - 128, cy + 34, 26, C['R'], bold=True, align='r')


def icon_dntp(ctx, cx, cy, t):
    cols = [hexc('#F87171'), hexc('#60A5FA'), hexc('#FBBF24'), hexc('#34D399')]
    for i, (L, col) in enumerate(zip("ATCG", cols)):
        x = cx + (-48 if i % 2 == 0 else 48)
        y = cy + (-46 if i < 2 else 46) + math.sin(t * 2 + i) * 4
        ctx.arc(x, y, 38, 0, 2 * math.pi)
        ctx.set_source_rgba(*col, 0.95)
        ctx.fill()
        text(ctx, L, x, y + 13, 38, (0.05, 0.08, 0.15), bold=True, align='c')


def icon_taq(ctx, cx, cy, t):
    draw_taq(ctx, cx, cy + math.sin(t * 2) * 5, 82, 1.0, 1)


def icon_buffer(ctx, cx, cy, t):
    x, y, w, h = cx - 42, cy - 100, 84, 200
    rrect(ctx, x, y + 30, w, h - 30, 22)
    ctx.set_source_rgba(*C['cool'], 0.45)
    ctx.fill()
    rrect(ctx, x, y, w, h, 24)
    ctx.set_source_rgba(1, 1, 1, 0.7)
    ctx.set_line_width(4)
    ctx.stroke()
    for i in range(5):
        u = (t * 0.5 + i * 0.2) % 1
        bx = cx + math.sin(i * 2.1 + t) * 18
        by = y + h - 16 - u * (h - 60)
        ctx.arc(bx, by, 5 + i % 3, 0, 2 * math.pi)
        ctx.set_source_rgba(1, 1, 1, 0.6 * (1 - u))
        ctx.fill()
    text(ctx, "Mg2+", cx, cy + 12, 30, C['white'], bold=True, align='c')


def scene_ingredients(ctx, t, seg):
    lt, d = t - seg['t0'], seg['dur']
    header(ctx, "PCR 反应的五种原料")
    items = [
        ("模板 DNA", "待扩增的 DNA，为新链合成提供模板", icon_template, C['plus_o']),
        ("一对引物", "F、R 两条短单链（约 18–25 nt），决定扩增的起点与终点", icon_primers, C['F']),
        ("dNTP", "dATP · dTTP · dCTP · dGTP，合成新链的原料", icon_dntp, C['plus_n']),
        ("Taq DNA 聚合酶", "来自嗜热菌，耐 95 °C 高温，催化新链合成", icon_taq, C['taq']),
        ("缓冲液 + Mg2+", "维持 pH 与离子环境，Mg2+ 是酶的辅助因子", icon_buffer, C['cool']),
    ]
    for i, (name, desc, ico, col) in enumerate(items):
        st = 0.5 + i * (d * 0.15)
        al = ease((lt - st) / 0.8)
        x = 110 + i * 350
        y = 170 + (1 - al) * 50
        card(ctx, x, y, 320, 620, fa=0.07, border=col, ba=0.6 * al, r=26)
        ctx.save()
        ico(ctx, x + 160, y + 150, t) if al > 0.99 else None
        ctx.restore()
        if al <= 0.99:
            ctx.push_group()
            ico(ctx, x + 160, y + 150, t)
            ctx.pop_group_to_source()
            ctx.paint_with_alpha(al)
        text(ctx, name, x + 160, y + 330, 34, col, al, bold=True, align='c')
        for j, ln in enumerate(wrap(ctx, desc, 25, 270)):
            text(ctx, ln, x + 160, y + 385 + j * 36, 25, C['text'], al * 0.9, align='c')
        ctx.arc(x + 160, y + 585, 22, 0, 2 * math.pi)
        ctx.set_source_rgba(*col, 0.9 * al)
        ctx.fill()
        text(ctx, str(i + 1), x + 160, y + 595, 26, (0.05, 0.08, 0.15), al, bold=True, align='c')


# ───────────────────────── 场景：三步循环概览 ─────────────────────────
def scene_overview(ctx, t, seg):
    lt, d = t - seg['t0'], seg['dur']
    header(ctx, "一轮循环 = 三个温度步骤")
    seq = [95, 57, 72]
    prog = clamp((lt - 1.0) / (d - 3.0))
    xp = 3 * prog
    cur = int(min(xp, 2.999))
    names = [('D', "① 变性", "双链解开成单链"), ('A', "② 退火", "引物结合到模板"), ('E', "③ 延伸", "Taq 酶合成新链")]
    for i, (ph, nm, ds) in enumerate(names):
        x, y = 110 + i * 595, 160
        act = (i == cur)
        card(ctx, x, y, 560, 350, fa=0.10 if act else 0.05, border=PHC[ph], ba=0.9 if act else 0.35, r=24, bw=3 if act else 2)
        text(ctx, nm, x + 28, y + 56, 40, PHC[ph], bold=True)
        text(ctx, PHTXT[ph], x + 532, y + 56, 38, C['white'], bold=True, align='r')
        text(ctx, f"{PHEN[ph]} · {ds}", x + 28, y + 100, 24, C['text'], 0.9)
        X0, SC = x + 50, 4.6
        cy = y + 235
        if ph == 'D':
            gap = 52 + 8 * math.sin(lt * 5)
            draw_strand(ctx, 0, 100, cy - gap / 2, '+', C['plus_o'], 9, X0=X0, SC=SC)
            draw_strand(ctx, 0, 100, cy + gap / 2, '-', C['minus_o'], 9, X0=X0, SC=SC)
            for k in range(9):
                xx = X0 + (k + 0.5) * 51
                ctx.set_source_rgba(1, 1, 1, 0.45)
                ctx.set_line_width(2)
                ctx.move_to(xx, cy - 8 + math.sin(lt * 9 + k) * 4)
                ctx.line_to(xx + 8, cy + 6)
                ctx.stroke()
        elif ph == 'A':
            draw_strand(ctx, 0, 100, cy - 24, '+', C['plus_o'], 9, X0=X0, SC=SC)
            draw_strand(ctx, 0, 100, cy + 24, '-', C['minus_o'], 9, X0=X0, SC=SC)
            a_ = ease((lt * 0.5) % 1.0 * 1.6)
            draw_strand(ctx, 25, 33 + 0, cy + 24 + 0, '+', C['F'], 9, X0=X0, SC=SC)
            draw_strand(ctx, 67, 75, cy - 24, '-', C['R'], 9, X0=X0, SC=SC)
            draw_rungs(ctx, 25, 33, cy + 24, cy + 24, 0, 9, X0=X0, SC=SC)
        else:
            f = (lt * 0.35) % 1.0
            draw_strand(ctx, 0, 100, cy - 24, '+', C['plus_o'], 9, X0=X0, SC=SC)
            draw_strand(ctx, 0, 100, cy + 24, '-', C['minus_o'], 9, X0=X0, SC=SC)
            tipu = 33 + f * 67
            draw_strand(ctx, 25, tipu, cy + 24, '+', C['plus_n'], 9, prim=(25, 33), primcol=C['F'], X0=X0, SC=SC)
            draw_taq(ctx, X0 + tipu * SC + 6, cy + 24, 19, 1.0, 1)
    draw_graph(ctx, 110, 540, 1750, 440, seq, xp if prog > 0 else 0.0, big=True)
    ctx.set_source_rgba(0, 0, 0, 0)


# ───────────────────────── 场景：3 轮 PCR 模拟 ─────────────────────────
RNG = random.Random(3)
PART = [(RNG.random(), RNG.random(), RNG.uniform(2, 5), RNG.uniform(0.15, 0.5)) for _ in range(46)]


def legend(ctx):
    items = [("原始 + 链", C['plus_o']), ("原始 − 链", C['minus_o']), ("新合成 + 链", C['plus_n']),
             ("新合成 − 链", C['minus_n']), ("引物 F", C['F']), ("引物 R", C['R']), ("Taq 酶", C['taq'])]
    x, y = 100, 128
    for name, col in items:
        rrect(ctx, x, y - 12, 30, 10, 5)
        ctx.set_source_rgba(*col, 1)
        ctx.fill()
        x += 40
        x += text(ctx, name, x, y, 21, C['text'], 0.95) + 24
    text(ctx, "箭头 → 3' 端", x, y, 21, C['dim'])


def draw_sim(ctx, t, seg):
    c, ph = seg['cyc'], seg['ph']
    p = (t - seg['t0']) / seg['dur']
    cy = CYCLES[c]
    din, slots = cy['din'], cy['slots']
    m_in, m = len(din), len(slots)
    lw = lw_of(m)
    col_ph = PHC[ph]
    header(ctx, "PCR 三轮扩增动态推演")
    legend(ctx)
    # 面板
    card(ctx, 70, 150, 1230, 640, fa=0.05, border=col_ph, ba=0.55, r=26, bw=2.5)
    rrect(ctx, 70, 150, 1230, 640, 26)
    ctx.set_source_rgba(*col_ph, 0.05 + 0.03 * math.sin(t * 2.0))
    ctx.fill()
    # 目标区域
    ctx.rectangle(xp_(25), 190, xp_(75) - xp_(25), 590)
    ctx.set_source_rgba(*C['gold'], 0.05)
    ctx.fill()
    ctx.set_dash([8, 8])
    for u in (25, 75):
        ctx.set_source_rgba(*C['gold'], 0.45)
        ctx.set_line_width(2)
        ctx.move_to(xp_(u), 188)
        ctx.line_to(xp_(u), 782)
        ctx.stroke()
    ctx.set_dash([])
    text(ctx, "目标扩增区域", (xp_(25) + xp_(75)) / 2, 178, 24, C['gold'], 0.95, bold=True, align='c')
    text(ctx, "F 引物位点", xp_(25) - 8, 178, 19, C['F'], 0.9, align='r')
    text(ctx, "R 引物位点", xp_(75) + 8, 178, 19, C['R'], 0.9)

    # 热粒子
    if ph == 'D':
        for (rx, ry, rs, rv) in PART:
            yy = 780 - ((t * rv * 60 + ry * 600) % 600)
            xx = 100 + rx * 1170 + math.sin(t * 2 + rx * 10) * 10
            ctx.arc(xx, yy, rs, 0, 2 * math.pi)
            ctx.set_source_rgba(1.0, 0.45, 0.25, 0.35 * (1 - (780 - yy) / 600))
            ctx.fill()

    # ── 各阶段
    if ph == 'D':
        q = clamp(p / 0.9)
        sep = ease((q - 0.28) / 0.5)
        rung_a = 1 - clamp((q - 0.2) / 0.22)
        amp = 3.0 * clamp(q / 0.15) * (1 - sep)
        lwd = lerp(lw_of(m_in), lw, sep)
        for j, (P, M) in enumerate(din):
            yP = lerp(row_y(j, m_in, '+'), row_y(2 * j, m, '+'), sep) + math.sin(t * 38 + j * 1.3) * amp
            yM = lerp(row_y(j, m_in, '-'), row_y(2 * j + 1, m, '-'), sep) + math.sin(t * 41 + j * 2.1 + 1) * amp
            ua, ub = max(P['x0'], M['x0']), min(P['x1'], M['x1'])
            draw_rungs(ctx, ua, ub, yP, yM, rung_a, lwd)
            for st, y in ((P, yP), (M, yM)):
                draw_strand(ctx, st['x0'], st['x1'], y, st['s'], scol(st), lwd, prim=st['prim'], primcol=pcol(st),
                            labels=(m <= 4 and sep > 0.9 or m_in <= 2 and sep < 0.1), glow=1.0 if is_exact(st) else 0.0)
        if c == 0 and 0.3 < q < 0.95:
            text(ctx, "氢键断裂 · 双链解开", xp_(50), YMID + 6, 30, C['hot'], 0.95 * ease((q - 0.3) / 0.15) * (1 - clamp((q - 0.8) / 0.15)), bold=True, align='c')
    elif ph == 'A':
        q = clamp(p / 0.88)
        for s, sl in enumerate(slots):
            T, N = sl['tpl'], sl['new']
            yT, yN = row_y(s, m, T['s']), row_y(s, m, N['s'])
            draw_strand(ctx, T['x0'], T['x1'], yT, T['s'], scol(T), lw, prim=T['prim'], primcol=pcol(T),
                        labels=(m <= 4), glow=1.0 if is_exact(T) else 0.0)
            st0 = 0.08 + 0.025 * s
            a = ease((q - st0) / 0.42)
            ox = (-1 if s % 2 == 0 else 1) * 240
            oy = (-1 if (s // 2) % 2 == 0 else 1) * 90 * (1 if N['s'] == '+' else -1)
            pa, pb = N['prim']
            if a > 0:
                yy = yN + (1 - a) * oy
                sh = (1 - a) * ox / SSC
                draw_strand(ctx, pa + sh, pb + sh, yy, N['s'], pcol(N), lw, alpha=clamp(a * 4), X0=SX0, SC=SSC)
                if a >= 1:
                    draw_rungs(ctx, pa, pb, yT, yN, 1.0, lw, step=1.6)
                    fl = clamp((q - (st0 + 0.42)) / 0.1)
                    if 0 < fl < 1:
                        cxp = xp_((pa + pb) / 2)
                        ctx.arc(cxp, yN, 20 + 50 * fl, 0, 2 * math.pi)
                        ctx.set_source_rgba(*pcol(N), 0.7 * (1 - fl))
                        ctx.set_line_width(4)
                        ctx.stroke()
                    if c == 0 and q > st0 + 0.5:
                        la = ease((q - st0 - 0.5) / 0.1)
                        if N['s'] == '-':
                            text(ctx, "引物 R", xp_(71), yN + 38, 22, C['R'], la, bold=True, align='c')
                        else:
                            text(ctx, "引物 F", xp_(29), yN - 20, 22, C['F'], la, bold=True, align='c')
    else:  # 'E'
        q = clamp(p / 0.9)
        taq_in = ease(q / 0.14)
        f = clamp((q - 0.14) / 0.66)
        f = lerp(f, ease(f), 0.35)
        taq_a = taq_in * (1 - clamp((q - 0.83) / 0.1))
        hl = ease((q - 0.84) / 0.1)
        for s, sl in enumerate(slots):
            T, N = sl['tpl'], sl['new']
            yT, yN = row_y(s, m, T['s']), row_y(s, m, N['s'])
            pa, pb = N['prim']
            if N['s'] == '-':
                tip = pa - f * (pa - N['x0'])
                u0, u1 = tip, N['x1']
            else:
                tip = pb + f * (N['x1'] - pb)
                u0, u1 = N['x0'], tip
            lab = (m <= 4)
            draw_strand(ctx, T['x0'], T['x1'], yT, T['s'], scol(T), lw, prim=T['prim'], primcol=pcol(T),
                        labels=lab, glow=1.0 if is_exact(T) else 0.0)
            ua, ub = max(T['x0'], u0), min(T['x1'], u1)
            draw_rungs(ctx, ua, ub, yT, yN, 1.0, lw, step=1.6)
            draw_strand(ctx, u0, u1, yN, N['s'], scol(N), lw, prim=N['prim'], primcol=pcol(N),
                        labels=(lab and f >= 0.999), glow=(hl if is_exact(N) else 0.0))
            if taq_a > 0.02:
                r = clamp(lay(m)[1] * 0.62, 14, 26)
                fd = -1 if N['s'] == '-' else 1
                tx = xp_(tip) + fd * r * 0.6
                ty = yN - (1 - taq_in) * 90
                for k in range(4):
                    u = (t * 1.3 + k * 0.25 + s * 0.13) % 1
                    ang = k * math.pi / 2 + s * 0.7
                    R = 80 * (1 - u)
                    if 0.14 < q < 0.8:
                        ctx.arc(tx + R * math.cos(ang), ty + R * math.sin(ang) * 0.8, 4.5, 0, 2 * math.pi)
                        ctx.set_source_rgba(*[hexc('#F87171'), hexc('#60A5FA'), hexc('#FBBF24'), hexc('#34D399')][k], 0.9 * u * taq_a)
                        ctx.fill()
                draw_taq(ctx, tx, ty, r, taq_a, fd)
                if c == 0 and s == 0:
                    text(ctx, "Taq DNA 聚合酶", tx, ty + r + 28, 22, C['taq'], taq_a, bold=True, align='c')
            if hl > 0.01:
                if c == 2 and is_exact(T) and is_exact(N):
                    sp, g = lay(m)
                    cyc_ = YMID + (s - (m - 1) / 2.0) * sp
                    rrect(ctx, xp_(25) - 16, cyc_ - g / 2 - 14, xp_(75) - xp_(25) + 32, g + 28, 14)
                    ctx.set_source_rgba(*C['gold'], 0.9 * hl * (0.7 + 0.3 * math.sin(t * 6)))
                    ctx.set_line_width(3.5)
                    ctx.stroke()
                    text(ctx, "目标产物", xp_(75) + 24, cyc_ + 8, 22, C['gold'], hl, bold=True)
                elif c == 1 and is_exact(N):
                    text(ctx, "目标长度", xp_(75) + 44, yN + 7, 21, C['gold'], hl, bold=True)
    draw_panel(ctx, t, seg, p)
    # 温度曲线
    seq = [PHT[x] for _ in range(3) for x in 'DAE']
    k = c * 3 + 'DAE'.index(ph)
    xp = k + clamp(p / 0.9)
    draw_graph(ctx, 70, 802, 1790, 190, seq, xp)


def draw_panel(ctx, t, seg, p):
    c, ph = seg['cyc'], seg['ph']
    X, Y, Wd, Hh = 1330, 150, 530, 640
    card(ctx, X, Y, Wd, Hh, fa=0.05, border=PHC[ph], ba=0.6, r=26, bw=2.5)
    text(ctx, f"第 {c + 1} 轮", X + 30, Y + 60, 46, C['white'], bold=True)
    text(ctx, "/ 共 3 轮", X + 30 + 190, Y + 60, 26, C['dim'])
    for i in range(3):
        ctx.arc(X + Wd - 110 + i * 34, Y + 46, 11, 0, 2 * math.pi)
        ctx.set_source_rgba(*C['gold'], 1.0 if i <= c else 0.18)
        ctx.fill()
    xp = c * 3 + 'DAE'.index(ph) + clamp(p / 0.9)
    seq = [PHT[x] for _ in range(3) for x in 'DAE']
    for i, pp in enumerate('DAE'):
        ry = Y + 92 + i * 72
        act = (pp == ph)
        rrect(ctx, X + 24, ry, 410, 62, 16)
        ctx.set_source_rgba(*PHC[pp], 0.32 if act else 0.07)
        if act:
            ctx.fill_preserve()
            ctx.set_source_rgba(*PHC[pp], 0.95)
            ctx.set_line_width(2.5)
            ctx.stroke()
        else:
            ctx.fill()
        ctx.arc(X + 58, ry + 31, 19, 0, 2 * math.pi)
        ctx.set_source_rgba(*PHC[pp], 1.0 if act else 0.5)
        ctx.fill()
        text(ctx, str(i + 1), X + 58, ry + 41, 24, (0.05, 0.08, 0.15), bold=True, align='c')
        text(ctx, PHN[pp], X + 92, ry + 41, 30, C['white'], 1.0 if act else 0.55, bold=act)
        text(ctx, PHTXT[pp], X + 422, ry + 41, 27, C['white'], 1.0 if act else 0.5, bold=act, align='r')
    draw_thermo(ctx, X + Wd - 48, Y + 100, 170, temp_at(xp, seq))
    text(ctx, f"{temp_at(xp, seq):.0f}°C", X + Wd - 48, Y + 322, 24, C['white'], bold=True, align='c')
    for j, ln in enumerate(DESC[ph]):
        text(ctx, ln, X + 30, Y + 360 + j * 36, 26, C['text'])
    for j, ln in enumerate(NOTE[(c, ph)]):
        text(ctx, ln, X + 30, Y + 478 + j * 32, 24, C['gold'], bold=True)
    # 计数
    cy_ = CYCLES[c]
    q = clamp(p / 0.9)
    use_out = (ph == 'E' and q >= 0.86)
    nd = len(cy_['dout'] if use_out else cy_['din'])
    ne = n_exact(cy_['dout'] if use_out else cy_['din'])
    pop = 1 + 0.28 * math.sin(math.pi * clamp((q - 0.86) / 0.1)) if (ph == 'E' and q >= 0.86) else 1.0
    for i, (lab, val, col) in enumerate((("DNA 双链分子数", nd, C['white']), ("目标长度双链数", ne, C['gold']))):
        bx = X + 24 + i * 252
        card(ctx, bx, Y + 548, 234, 80, fa=0.08, border=col, ba=0.5, r=14)
        text(ctx, lab, bx + 117, Y + 572, 19, C['dim'], align='c')
        ctx.save()
        ctx.translate(bx + 117, Y + 618)
        ctx.scale(pop, pop)
        text(ctx, str(val), 0, 0, 44, col, bold=True, align='c')
        ctx.restore()


# ───────────────────────── 场景：指数增长 ─────────────────────────
def scene_growth(ctx, t, seg):
    lt, d = t - seg['t0'], seg['dur']
    header(ctx, "指数扩增规律")
    rows = [(1, "2", "0"), (2, "4", "0"), (3, "8", "2"), (4, "16", "8"), (10, "1,024", "1,004"),
            (20, "1,048,576", "1,048,536"), (30, "1,073,741,824", "1,073,741,764")]
    x0, y0 = 100, 160
    colw = [130, 330, 400]
    heads = ["循环数 n", "DNA 总数 = 2^n", "目标产物 = 2^n − 2n"]
    card(ctx, x0, y0, 900, 80, fa=0.12, border=C['cool'], ba=0.6, r=16)
    xx = x0
    for h_, w_ in zip(heads, colw):
        text(ctx, h_, xx + w_ / 2 + 5, y0 + 52, 27, C['cool'], bold=True, align='c')
        xx += w_ + 20
    for i, (n, tot, tgt) in enumerate(rows):
        st = 0.8 + i * (d * 0.075)
        al = ease((lt - st) / 0.6)
        y = y0 + 95 + i * 76 + (1 - al) * 25
        hot = (n == 3)
        card(ctx, x0, y, 900, 66, fa=0.06 + (0.08 if hot else 0), border=C['gold'] if hot else None, ba=0.7 * al, r=14)
        xx = x0
        for val, w_, col in zip((str(n), tot, tgt), colw, (C['white'], C['white'], C['gold'])):
            text(ctx, val, xx + w_ / 2 + 5, y + 46, 33 if len(val) < 12 else 29, col, al, bold=True, align='c')
            xx += w_ + 20
    # 柱状图
    bx0, by0, bh = 1090, 790, 520
    card(ctx, 1040, 150, 820, 640, fa=0.05, border=C['white'], ba=0.15, r=24)
    text(ctx, "前 10 轮：DNA 总数 vs 目标产物", 1450, 205, 27, C['text'], bold=True, align='c')
    for i in range(10):
        n = i + 1
        st = 1.0 + i * (d * 0.055)
        g = ease_out((lt - st) / 0.7)
        bw = 58
        x = bx0 + 12 + i * 74
        tot, tgt = 2 ** n, 2 ** n - 2 * n
        h1, h2 = bh * tot / 1024 * g, bh * tgt / 1024 * g
        rrect(ctx, x, by0 - 50 - h1, bw, max(h1, 1), 6)
        ctx.set_source_rgba(*C['plus_o'], 0.85)
        ctx.fill()
        if h2 > 0:
            rrect(ctx, x + 10, by0 - 50 - h2, bw - 20, max(h2, 1), 5)
            ctx.set_source_rgba(*C['gold'], 0.95)
            ctx.fill()
        text(ctx, str(n), x + bw / 2, by0 - 20, 22, C['dim'], align='c')
        if g > 0.9 and n >= 8:
            text(ctx, f"{tot:,}", x + bw / 2, by0 - 58 - h1, 17, C['white'], 0.9, align='c')
    rrect(ctx, 1090, 225, 22, 14, 4)
    ctx.set_source_rgba(*C['plus_o'], 1)
    ctx.fill()
    text(ctx, "DNA 总数", 1120, 238, 20, C['text'])
    rrect(ctx, 1250, 225, 22, 14, 4)
    ctx.set_source_rgba(*C['gold'], 1)
    ctx.fill()
    text(ctx, "目标产物", 1280, 238, 20, C['text'])
    al = ease((lt - d * 0.72) / 0.8)
    if al > 0:
        card(ctx, 100, 840, 900, 130, fa=0.10, border=C['gold'], ba=0.8 * al, r=20)
        text(ctx, "30 轮 ≈ 10.7 亿个拷贝", 550, 905, 50, C['gold'], al, bold=True, align='c')
        text(ctx, "目标产物占绝对多数", 550, 950, 26, C['text'], al, align='c')


# ───────────────────────── 场景：总结 ─────────────────────────
def scene_end(ctx, t, seg):
    lt, d = t - seg['t0'], seg['dur']
    header(ctx, "核心原理回顾")
    cx, cy, R = 520, 520, 230
    nodes = [('D', -90), ('A', 30), ('E', 150)]
    ctx.set_line_width(10)
    ctx.arc(cx, cy, R, 0, 2 * math.pi)
    ctx.set_source_rgba(1, 1, 1, 0.12)
    ctx.stroke()
    ang = lt * 1.2
    for k in range(3):
        a0 = math.radians(nodes[k][1]) + 0.35
        a1 = math.radians(nodes[(k + 1) % 3][1] + (360 if k == 2 else 0)) - 0.35
        ctx.arc(cx, cy, R, a0, a1)
        ctx.set_source_rgba(*PHC[nodes[k][0]], 0.9)
        ctx.set_line_width(10)
        ctx.stroke()
    dx, dy = cx + R * math.cos(ang), cy + R * math.sin(ang)
    ctx.arc(dx, dy, 14, 0, 2 * math.pi)
    ctx.set_source_rgba(1, 1, 1, 1)
    ctx.fill()
    for ph, a in nodes:
        x, y = cx + R * math.cos(math.radians(a)), cy + R * math.sin(math.radians(a))
        ctx.arc(x, y, 62, 0, 2 * math.pi)
        ctx.set_source_rgba(*PHC[ph], 0.95)
        ctx.fill()
        text(ctx, PHN[ph], x, y + 4, 36, (0.04, 0.07, 0.14), bold=True, align='c')
        text(ctx, PHTXT[ph], x, y + 38, 22, (0.04, 0.07, 0.14), bold=True, align='c')
    text(ctx, "循环", cx, cy + 8, 46, C['white'], bold=True, align='c')
    text(ctx, "× 25–35 次", cx, cy + 50, 26, C['dim'], align='c')
    pts = [("每轮循环：变性 → 退火 → 延伸", C['cool']),
           ("引物决定扩增的起点与终点", C['F']),
           ("第 3 轮首次出现目标长度双链 DNA", C['gold']),
           ("DNA 总数 2^n 指数增长，目标产物 2^n − 2n", C['ext'])]
    for i, (s, col) in enumerate(pts):
        al = ease((lt - 0.8 - i * d * 0.12) / 0.7)
        y = 220 + i * 150 + (1 - al) * 30
        card(ctx, 940, y, 900, 120, fa=0.07, border=col, ba=0.6 * al, r=20)
        ctx.arc(1000, y + 60, 26, 0, 2 * math.pi)
        ctx.set_source_rgba(*col, al)
        ctx.fill()
        text(ctx, str(i + 1), 1000, y + 71, 30, (0.05, 0.08, 0.15), al, bold=True, align='c')
        text(ctx, s, 1050, y + 72, 33, C['white'], al, bold=True)
    al = ease((lt - d * 0.7) / 0.8)
    text(ctx, "感谢观看", 1390, 880, 64, C['gold'], al, bold=True, align='c')


SCENES = dict(title=scene_title, intro=scene_intro, ingredients=scene_ingredients, overview=scene_overview,
              sim=draw_sim, growth=scene_growth, end=scene_end)


def render_frame(ctx, i):
    t = i / FPS
    idx, seg = seg_at(t)
    draw_bg(ctx, t)
    SCENES[seg['kind']](ctx, t, seg)
    draw_sub(ctx, t, seg)
    lt = t - seg['t0']
    a = 0.0
    if idx == 0:
        a = 1 - clamp(lt / 0.6)
    elif SEGS[idx - 1]['kind'] != seg['kind']:
        a = 1 - clamp(lt / 0.45)
    te = seg['t0'] + seg['dur'] - t
    if idx == len(SEGS) - 1:
        a = max(a, 1 - clamp(te / 1.0))
    elif SEGS[idx + 1]['kind'] != seg['kind']:
        a = max(a, 1 - clamp(te / 0.45))
    if a > 0.005:
        ctx.rectangle(0, 0, W, H)
        ctx.set_source_rgba(0.03, 0.05, 0.1, a)
        ctx.fill()


# ───────────────────────── 渲染调度 ─────────────────────────
_S = None


def surf():
    global _S
    if _S is None:
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        c = cairo.Context(s)
        c.set_antialias(cairo.ANTIALIAS_BEST)
        _S = (s, c)
    return _S


CH = 90


def render_chunk(ci):
    s, ctx = surf()
    f0, f1 = ci * CH, min(NFRAMES, (ci + 1) * CH)
    part = os.path.join(HERE, 'parts', f'part_{ci:04d}.mp4')
    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', f'{W}x{H}', '-r', str(FPS),
           '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p', '-c:v', 'libx264',
           '-preset', 'medium', '-crf', '17', '-g', '30', '-threads', '1', '-colorspace', 'bt709',
           '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv', part]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(f0, f1):
        ctx.save()
        render_frame(ctx, i)
        ctx.restore()
        s.flush()
        pr.stdin.write(bytes(s.get_data()))
    pr.stdin.close()
    pr.wait()
    return ci


def build_audio():
    """旁白按片段起点对齐 + 轻柔环境音乐。"""
    sr = 44100
    total = int((TOTAL + 1.0) * sr)
    mix_ = np.zeros((total, 2), dtype=np.float32)
    have = False
    for sg in SEGS:
        fp = os.path.join(HERE, 'audio', f"{sg['id']}.mp3")
        if not os.path.exists(fp):
            continue
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', fp, '-f', 's16le', '-ac', '1', '-ar', str(sr), '-'],
                             capture_output=True).stdout
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        s0 = int((sg['t0'] + 0.3) * sr)
        n = min(len(a), total - s0)
        mix_[s0:s0 + n, 0] += a[:n]
        mix_[s0:s0 + n, 1] += a[:n]
        have = True
    # 环境音乐
    tt = np.arange(total) / sr
    chords = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (261.63, 329.63, 392.0), (196.0, 246.94, 293.66)]
    pad = np.zeros(total, dtype=np.float32)
    for i, ch in enumerate(chords):
        seg_len = 8.0
        for k in range(int(TOTAL // seg_len) + 2):
            if k % 4 != i:
                continue
            a0, a1 = int(k * seg_len * sr), min(total, int((k + 1) * seg_len * sr + sr))
            if a0 >= total:
                continue
            x = tt[a0:a1] - k * seg_len
            env = np.clip(x / 2.0, 0, 1) * np.clip((seg_len + 1 - x) / 2.0, 0, 1)
            sig = sum(np.sin(2 * np.pi * f * x) + 0.4 * np.sin(2 * np.pi * 2 * f * x) for f in ch) / 3.0
            pad[a0:a1] += (sig * env * (0.8 + 0.2 * np.sin(2 * np.pi * 0.2 * x))).astype(np.float32)
    fade = np.clip(tt / 3.0, 0, 1) * np.clip((TOTAL - tt) / 3.0, 0, 1)
    pad *= (0.05 * fade).astype(np.float32)
    mix_[:, 0] += pad
    mix_[:, 1] += pad
    mx = np.max(np.abs(mix_))
    if mx > 0.95:
        mix_ *= 0.95 / mx
    out = os.path.join(HERE, 'audio_mix.wav')
    with wave.open(out, 'wb') as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((mix_ * 32767).astype(np.int16).tobytes())
    return out


if __name__ == '__main__':
    mode = sys.argv[1]
    os.makedirs(os.path.join(HERE, 'parts'), exist_ok=True)
    os.makedirs(os.path.join(HERE, 'preview'), exist_ok=True)
    print(f"总时长 {TOTAL:.1f}s, {NFRAMES} 帧")
    if mode == 'test':
        s, ctx = surf()
        for a in sys.argv[2:]:
            if '@' in a:
                sid, pr_ = a.split('@')
                sg_ = [x for x in SEGS if x['id'] == sid][0]
                a = sg_['t0'] + float(pr_) * sg_['dur']
            i = int(float(a) * FPS)
            ctx.save()
            render_frame(ctx, i)
            ctx.restore()
            s.write_to_png(os.path.join(HERE, 'preview', f't_{float(a):06.2f}.png'))
            print('saved', a)
    elif mode == 'full':
        nchunks = int(math.ceil(NFRAMES / CH))
        import time
        t0 = time.time()
        with Pool(2) as pool:
            for k, ci in enumerate(pool.imap_unordered(render_chunk, range(nchunks))):
                print(f"chunk {k + 1}/{nchunks} done  elapsed {time.time() - t0:.0f}s", flush=True)
        lst = os.path.join(HERE, 'parts', 'list.txt')
        with open(lst, 'w') as f:
            for ci in range(nchunks):
                f.write(f"file 'part_{ci:04d}.mp4'\n")
        silent = os.path.join(HERE, 'video_silent.mp4')
        subprocess.check_call(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', silent])
        wav = build_audio()
        final = os.path.join(HERE, 'PCR_原理与3轮扩增动态推演.mp4')
        subprocess.check_call(['ffmpeg', '-y', '-loglevel', 'error', '-i', silent, '-i', wav, '-c:v', 'copy', '-c:a', 'aac',
                               '-b:a', '192k', '-shortest', '-movflags', '+faststart', final])
        print('DONE', final)
