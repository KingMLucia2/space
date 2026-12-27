# 六足机器人（Libot 套件，18 个双轴总线舵机）塑料结构件 —— CadQuery 参数化模型
#
# 用 PETG 打印件替换商家的铝板折弯件。所有和舵机、舵盘、脚垫、电子件配合的孔位和关节间距都和原图纸一样：
#   髋轴到股轴 42 mm，股轴到膝轴 75 mm，膝轴到脚架端面 112.4 mm，舵盘处支架内宽 52 mm。
#
#   原来（铝）                                   现在（PETG）
#   机身板 diban ×2                              body_top ×1（带对接接口 UDI-1 的 4 个 M4 孔）、body_bottom ×1
#   十字 U 架 ×6                                 cross_u ×6
#   侧 C 支架 ×6                                 link_c ×6
#   腿侧板 ×12 + 装饰板 ×6 + 脚架 ×6             tibia ×6（四件合一，A 字形整体件）
#   （新增）                                     dock_spacer ×4（对接底板垫柱，装 UDI-1 被动端时才用）
#
# 用法：python libot.py [输出目录]     默认输出到上一级（hexapod/）：stl/（打印朝向）、step/（装配坐标）
# 单位 mm。各零件的局部坐标系见各函数说明；PLACE 给出放回原装配体所需的变换。
import math, os, sys
import cadquery as cq

P = {
    # 舵盘接口（主、副舵盘相同）：中心孔让开舵盘凸台和 M3 螺丝头，4 个 M2 自攻螺丝在 r7 圆上
    'horn_c': 4.2, 'horn_pcr': 7.0, 'arm_in': 26.1,      # arm_in：两侧支架内壁离中线（原来 26，打印件多留 0.1）
    # M2 自攻螺丝（原装 M2×5，盘头 Ø4 × 1.6）：过孔、沉头孔、螺丝头下面留的厚度（和原来铝板一样 2 mm，螺丝长度不变）
    'm2': 2.4, 'm2_head': 4.8, 'm2_seat': 2.0,
    'm3': 3.4, 'm4': 4.5,
    # 十字 U 架
    'cu_arm_t': 4.2, 'cu_w': 22.6, 'cu_web': (-3.2, 5.2), 'cu_px': -20.0, 'cu_pz': 22.0, 'cu_cham': 2.4, 'cu_gus': 5.4, 'cu_fil': 9.0,
    # 侧 C 支架
    'lc_in': 20.25, 'lc_side_t': 2.6, 'lc_base_t': 2.0, 'lc_seat': 1.8,
    # 小腿（a 横向、b 高度、c 沿腿，原点 = 膝轴）
    'tb_t': 3.0, 'tb_b': 10.0, 'tb_c1': 62.0, 'tb_tip_c': 112.4, 'tb_tip_a': 9.0, 'tb_tip_t': 4.6,
    'tb_bar': 1.8, 'tb_bar_c': 60.5, 'nut_af': 5.7, 'nut_d': 1.3,
    # 机身板（u, v 平面，w 向上）
    'bd_top_t': 4.0, 'bd_bot_t': 3.0, 'dock_r': 46.0, 'dock_pad': 8.5, 'dock_rib': 9.0, 'spacer_h': 10.0,
}

# 机身板：原图纸的孔（u, v, 半径）。u 左右对称，只列 u ≥ 0 的一半；v 正方向 = 原图纸 −Z 方向
SERVO_HOLES = [(57.0, 7.0), (57.0, -7.0), (50.0, 0.0), (50.0, 7.5), (50.0, -7.5)]     # 中间两个髋舵机：上面 3 颗、下面 2 颗，两种孔位都留
for s in (1, -1):
    SERVO_HOLES += [(52.07, 67.4 * s), (47.47, 62.1 * s), (42.17, 77.3 * s), (42.17, 67.4 * s), (36.86, 72.7 * s)]
M2_HOLES = [(18.0, -53.63), (7.5, 61.14), (7.5, -61.14)]
M3_HOLES = [(25.0, 13.37), (21.0, -6.63), (21.0, -69.63), (7.0, 68.14), (7.0, 51.37), (7.0, 0.0), (7.0, -68.14),
            (0.0, 68.14), (0.0, 61.14), (0.0, 45.14), (0.0, 38.14), (0.0, 31.14), (0.0, 7.0), (0.0, 0.0), (0.0, -7.0), (0.0, -61.14), (0.0, -68.14)]
OUTLINE = [(15.25, 72.6), (39.1, 78.5), (40.6, 80.0), (43.7, 80.0), (54.8, 68.9), (54.8, 65.9), (53.2, 64.3), (47.4, 40.5), (47.4, 15.0),
           (55.6, 10.0), (57.8, 10.0), (60.0, 7.8)]                                     # 第一象限，按对称补全
WINDOW = {1: [(7.5, 27.5), (10.0, 25.0), (37.5, 25.0), (40.0, 27.5), (40.0, 53.5), (38.0, 55.5), (27.8, 55.5), (9.8, 47.5), (7.5, 43.9)],
          -1: [(7.5, 27.5), (10.0, 25.0), (37.5, 25.0), (40.0, 27.5), (40.0, 53.5), (38.0, 55.5), (27.8, 55.5), (9.8, 47.5), (7.5, 43.9)]}


def box(x0, x1, y0, y1, z0, z1):
    return cq.Workplane('XY').box(x1 - x0, y1 - y0, z1 - z0, centered=False).translate((x0, y0, z0))


def rod(axis, c, r, lo, hi):
    """轴向圆柱：axis = 'x'/'y'/'z'，c = 另外两个坐标（按 xyz 顺序），范围 lo~hi"""
    d = {'x': cq.Vector(1, 0, 0), 'y': cq.Vector(0, 1, 0), 'z': cq.Vector(0, 0, 1)}[axis]
    p = {'x': (lo, c[0], c[1]), 'y': (c[0], lo, c[1]), 'z': (c[0], c[1], lo)}[axis]
    return cq.Workplane(cq.Solid.makeCylinder(r, hi - lo, cq.Vector(*p), d))


def poly(plane, pts, lo, hi):
    """平面多边形拉伸。plane: 'xy' 沿 z；'xz' 沿 y；'yz' 沿 x"""
    v = {'xy': lambda p: (p[0], p[1], lo), 'xz': lambda p: (p[0], lo, p[1]), 'yz': lambda p: (lo, p[0], p[1])}[plane]
    d = {'xy': (0, 0, hi - lo), 'xz': (0, hi - lo, 0), 'yz': (hi - lo, 0, 0)}[plane]
    w = cq.Wire.makePolygon([cq.Vector(*v(p)) for p in pts], close=True)
    return cq.Workplane(cq.Solid.extrudeLinear(w, [], cq.Vector(*d)))


def horn_cut(axis, c, side, inner, outer):
    """舵盘接口：中心孔 + 4 个 M2 过孔 + 外侧沉头孔。side = ±1 为支架臂在哪一侧，inner/outer 为臂的内外面（绝对值）"""
    lo, hi = sorted((side * (inner - 1), side * (outer + 1)))
    k = rod(axis, c, P['horn_c'], lo, hi)
    hs = sorted((side * (inner + P['m2_seat']), side * (outer + 1)))
    for dx, dy in ((7, 0), (-7, 0), (0, 7), (0, -7)):
        q = (c[0] + dx, c[1] + dy)
        k = k.union(rod(axis, q, P['m2'] / 2, lo, hi)).union(rod(axis, q, P['m2_head'] / 2, *hs))
    return k


# ———————————— 十字 U 架（髋轴 ↔ 股轴） ————————————
def cross_u():
    """坐标同原图纸“十字U”：腹板在 y≈0；X 向两臂朝 −y，轴心 y = −20（轴向 x）；Z 向两臂朝 +y，轴心 y = +22（轴向 z）。"""
    a0, t, hw = P['arm_in'], P['cu_arm_t'], P['cu_w'] / 2
    a1 = a0 + t
    y0, y1 = P['cu_web']
    web = box(-a1, a1, y0, y1, -hw, hw).union(box(-hw, hw, y0, y1, -a1, a1))
    web = web.edges('|Y').edges(cq.selectors.BoxSelector((-hw - 1, y0 - 1, -hw - 1), (hw + 1, y1 + 1, hw + 1))).fillet(P['cu_fil'])
    b = web
    g = P['cu_gus']
    for s in (1, -1):
        # X 向臂（朝 −y）和内角加强角
        yp = P['cu_px']
        b = b.union(box(min(s * a0, s * a1), max(s * a0, s * a1), yp, y1, -hw, hw)).union(rod('x', (yp, 0), hw, *sorted((s * a0, s * a1))))
        b = b.union(poly('xy', [(s * a0, y0), (s * (a0 - g), y0), (s * a0, y0 - g)], -hw, hw))
        # Z 向臂（朝 +y）
        yp = P['cu_pz']
        b = b.union(box(-hw, hw, y0, yp, min(s * a0, s * a1), max(s * a0, s * a1))).union(rod('z', (0, yp), hw, *sorted((s * a0, s * a1))))
        b = b.union(poly('yz', [(y1, s * a0), (y1, s * (a0 - g)), (y1 + g, s * a0)], -hw, hw))
    # 八条外棱倒角：斜 45° 立着打印时，其中两条就是贴床的平边
    c = P['cu_cham']
    for sx in (1, -1):
        for sz in (1, -1):
            b = b.cut(poly('xz', [(sx * (a1 + .1), sz * (hw - c)), (sx * (a1 + .1), sz * (hw + .1)), (sx * (a1 - c), sz * (hw + .1))], -40, 40))
            b = b.cut(poly('xz', [(sx * (hw - c), sz * (a1 + .1)), (sx * (hw + .1), sz * (a1 + .1)), (sx * (hw + .1), sz * (a1 - c))], -40, 40))
    for s in (1, -1):
        b = b.cut(horn_cut('x', (P['cu_px'], 0), s, a0, a1)).cut(horn_cut('z', (0, P['cu_pz']), s, a0, a1))
        # 臂端内侧导入斜面：舵盘中心凸台滑入时把臂撑开
        b = b.cut(poly('xy', [(s * (a0 - .1), P['cu_px'] - hw - .1), (s * (a0 + 1.2), P['cu_px'] - hw - .1), (s * (a0 - .1), P['cu_px'] - hw + 3)], -hw, hw))
        b = b.cut(poly('yz', [(P['cu_pz'] + hw + .1, s * (a0 - .1)), (P['cu_pz'] + hw + .1, s * (a0 + 1.2)), (P['cu_pz'] + hw - 3, s * (a0 - .1))], -hw, hw))
    return b.cut(rod('y', (0, 0), 6.0, -10, 10))       # 中心过线孔


# ———————————— 侧 C 支架（两个舵机背靠背：股舵机 ↔ 膝舵机） ————————————
def link_c():
    """坐标同原图纸“侧c支架”：底板在 y ≥ 0，两侧板在 x = ±20.25 外侧、y −20~0。两种舵机孔位两侧都留，左右腿通用。"""
    xi, xo, bt = P['lc_in'], P['lc_in'] + P['lc_side_t'], P['lc_base_t']
    b = box(-xo, xo, 0, bt, -19, 19)
    for s in (1, -1):
        b = b.union(box(*sorted((s * xi, s * xo)), -20, bt, -19, 19))
    b = b.edges('|Z').edges('>Y').chamfer(1.4)
    b = b.edges('|X').edges('<Y').chamfer(1.5)
    for s in (1, -1):                                      # 底板两端圆弧缺口：给舵机插头让位（同原图纸 r36）
        b = b.cut(rod('y', (0, s * 52), 36, -1, bt + 1).intersect(box(-14.6, 14.6, -1, bt + 1, -20, 20)))
    b = b.cut(box(-12, 12, -1, bt + 1, -6.5, 6.5).edges('|Y').chamfer(4))
    for s in (1, -1):
        lo, hi = sorted((s * (xi - 1), s * (xo + 1)))
        hd = sorted((s * (xi + P['lc_seat']), s * (xo + 1)))
        for sz in (1, -1):
            for y, z in ((-10, 9.6), (-17, 16.6), (-3, 16.6), (-2.5, 9.5), (-17.5, 9.5)):
                b = b.cut(rod('x', (y, z * sz), P['m2'] / 2, lo, hi)).cut(rod('x', (y, z * sz), P['m2_head'] / 2, *hd))
        b = b.cut(poly('yz', [(-3.5, 0), (-6.5, 4.5), (-13.5, 4.5), (-16.5, 0), (-13.5, -4.5), (-6.5, -4.5)], lo, hi))
    return b


# ———————————— 小腿（四件合一） ————————————
def tibia_profile():
    """A 字形外轮廓和内轮廓（a, c 平面，a ≥ 0 一半）"""
    a0, t, c1 = P['arm_in'], P['tb_t'], P['tb_c1']
    tip, ta, tt = P['tb_tip_c'], P['tb_tip_a'], P['tb_tip_t']
    a1 = a0 + t
    # 斜边方向和法向厚度
    dx, dy = (a1 - ta), (tip - 3 - c1)
    L = math.hypot(dx, dy)
    k = t * L / dy                                          # 斜壁在 a 方向的厚度
    outer = [(a1, -P['tb_b']), (a1, c1), (ta, tip - 3), (ta - 2, tip)]
    slope = lambda c: a1 - dx * (c - c1) / dy               # 外斜边在高度 c 处的 a
    cj = c1 + (a1 - k - a0) * dy / dx                       # 内斜边与内直壁的交点
    ci = tip - tt
    inner = [(a0, -P['tb_b']), (a0, cj), (slope(ci) - k, ci)]
    return outer, inner


def tibia():
    """局部坐标 x = a（横向），y = b（腿高方向），z = c（沿腿，原点 = 膝轴，+c 朝脚）。侧放打印：b 方向竖直。"""
    hb = P['tb_b']
    a0, a1 = P['arm_in'], P['arm_in'] + P['tb_t']
    o, i = tibia_profile()
    b = poly('xz', o + [(-x, z) for x, z in reversed(o)], -hb, hb)
    b = b.cut(poly('xz', i + [(-x, z) for x, z in reversed(i)], -hb - 1, hb + 1))
    # 膝端：以膝轴为圆心修圆
    b = b.cut(box(-40, 40, -hb - 1, hb + 1, -hb - 1, 0).cut(rod('x', (0, 0), hb, -41, 41)))
    # 内角加强：斜壁和脚端板之间
    ci = P['tb_tip_c'] - P['tb_tip_t']
    # 减重窗：上下 45° 倒角的长方孔，侧放打印时不用支撑
    w, h, k = 11.0, 2 * hb - 9.0, 3.8
    def octo(c, w=w):
        return [(-h / 2, c - w / 2 + k), (-h / 2 + k, c - w / 2), (h / 2 - k, c - w / 2), (h / 2, c - w / 2 + k),
                (h / 2, c + w / 2 - k), (h / 2 - k, c + w / 2), (-h / 2 + k, c + w / 2), (-h / 2, c + w / 2 - k)]
    for c in (22.0, 37.0, 52.0, 69.5, 84.5):
        b = b.cut(poly('yz', octo(c), -40, 40))
    for s in (1, -1):
        b = b.cut(horn_cut('x', (0, 0), s, a0, a1))
        b = b.cut(poly('xz', [(s * (a0 - .1), -hb - .1), (s * (a0 + 1.2), -hb - .1), (s * (a0 - .1), -hb + 3)], -hb, hb))
    if P['tb_bar']:                                         # 横梁：把两侧直壁拉住，侧向更硬（原来装饰板的位置附近）
        cb, tb = P['tb_bar_c'], P['tb_bar']
        bar = box(-a0 - .5, a0 + .5, -hb, hb, cb - tb / 2, cb + tb / 2)
        for q in (-13.5, 0, 13.5):
            bar = bar.cut(poly('xy', [(q + u, v) for u, v in ((-6, -hb + 7), (-2.2, -hb + 3.2), (2.2, -hb + 3.2), (6, -hb + 7), (6, hb - 7), (2.2, hb - 3.2), (-2.2, hb - 3.2), (-6, hb - 7))], 0, 100))
        b = b.union(bar)
    # 脚端：M3×10 螺丝孔 + 内侧六角螺母槽（尖朝上，免支撑）
    b = b.cut(rod('z', (0, 0), P['m3'] / 2, ci - 1, P['tb_tip_c'] + 1))
    r = P['nut_af'] / math.sqrt(3)
    hexa = [(r * math.sin(math.radians(60 * q)), r * math.cos(math.radians(60 * q))) for q in range(6)]
    return b.cut(poly('xy', hexa, ci - 1, ci + P['nut_d']))


# ———————————— 机身板 ————————————
def body_plate(top=True):
    """u, v = x, y；厚度沿 z，内面（贴舵机）z = 0，外面 z = t。下板装机时翻过来。top：带对接接口 UDI-1 的 4 个 M4 孔。"""
    t = P['bd_top_t'] if top else P['bd_bot_t']
    q = OUTLINE
    pts = q + [(x, -y) for x, y in reversed(q)] + [(-x, -y) for x, y in q] + [(-x, y) for x, y in reversed(q)]
    b = poly('xy', pts, 0, t)
    for sx in (1, -1):
        for sy in (1, -1):
            b = b.cut(poly('xy', [(sx * x, sy * y) for x, y in WINDOW[1]], -1, t + 1))
    if top:
        d = P['dock_r'] / math.sqrt(2)
        for sx in (1, -1):
            for sy in (1, -1):
                b = b.union(rod('z', (sx * d, sy * d), P['dock_pad'], 0, t))
                # 斜筋：对接孔 → 四角的髋舵机，吊起整机时传力
                p, q, w2 = (d, d), (43.5, 60.0), P['dock_rib'] / 2
                L = math.hypot(q[0] - p[0], q[1] - p[1]); nx, ny = -(q[1] - p[1]) / L * w2, (q[0] - p[0]) / L * w2
                rib = [(p[0] + nx, p[1] + ny), (q[0] + nx, q[1] + ny), (q[0] - nx, q[1] - ny), (p[0] - nx, p[1] - ny)]
                b = b.union(poly('xy', [(sx * x, sy * y) for x, y in rib], 0, t))
                b = b.cut(rod('z', (sx * d, sy * d), P['m4'] / 2, -1, t + 1))
    for lst, r in ((M2_HOLES, P['m2'] / 2), (M3_HOLES, P['m3'] / 2), (SERVO_HOLES, P['m2'] / 2)):
        for x, y in lst:
            for s in ((1, -1) if x > 0 else (1,)):
                b = b.cut(rod('z', (s * x, y), r, -1, t + 1))
                if lst is SERVO_HOLES:
                    b = b.cut(rod('z', (s * x, y), P['m2_head'] / 2, P['m2_seat'], t + 1))
    return b


def dock_spacer():
    """对接底板垫柱：把 UDI-1 被动端底板垫高到十字 U 架上臂以上（底板 Ø140 会盖到中间两个髋关节）"""
    h = P['spacer_h']
    return rod('z', (0, 0), 6.0, 0, h).cut(rod('z', (0, 0), P['m4'] / 2, -1, h + 1))


PARTS = {  # 名称: (生成函数, 数量, 中文名)
    'body_top': (lambda: body_plate(True), 1, '机身上板'), 'body_bottom': (lambda: body_plate(False), 1, '机身下板'),
    'cross_u': (cross_u, 6, '十字U架'), 'link_c': (link_c, 6, '侧C支架'), 'tibia': (tibia, 6, '小腿'), 'dock_spacer': (dock_spacer, 4, '对接垫柱'),
}


def print_pose(name, wp):
    """建议的打印朝向，底面落在 z = 0，XY 居中"""
    if name == 'cross_u':
        wp = wp.rotate((0, 0, 0), (0, 1, 0), 45)             # 绕腿的方向转 45°，两条倒角边贴床
    elif name == 'link_c':
        wp = wp.rotate((0, 0, 0), (1, 0, 0), -90)            # 底板贴床，两侧板朝上
    elif name == 'tibia':
        wp = wp.rotate((0, 0, 0), (1, 0, 0), 90)             # 侧放
    bb = wp.val().BoundingBox()
    return wp.translate((-(bb.xmin + bb.xmax) / 2, -(bb.ymin + bb.ymax) / 2, -bb.zmin))


def main(out):
    for d in ('stl', 'step'):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    tot = 0
    for k, (fn, n, cn) in PARTS.items():
        w = fn(); s = w.val()
        assert s.isValid() and len(w.solids().vals()) == 1, k
        cq.exporters.export(w, os.path.join(out, 'step', f'{k}.step'))
        pp = print_pose(k, w)
        cq.exporters.export(pp, os.path.join(out, 'stl', f'{k}.stl'), tolerance=0.02, angularTolerance=0.15)
        bb = pp.val().BoundingBox(); m = s.Volume() / 1000 * 1.27
        tot += m * n if k != 'dock_spacer' else 0
        print(f'{cn:6s} {k:12s} ×{n}  打印外形 {bb.xlen:6.1f} × {bb.ylen:6.1f} × {bb.zlen:5.1f}  体积 {s.Volume() / 1000:6.2f} cm³  实心 {m:5.1f} g/件')
    print(f'实心总重（不含垫柱）{tot:.0f} g；原铝件 614 g')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
