# 六合 通用对接接口 UDI-1（第一版原型）参数化模型 —— CadQuery
#
# 主动端（装在无人机腹部）：朝下张开的 45° 导向喇叭 + 3 个弹簧锁舌 + 凸轮环（舵机经齿轮带动）+ 顶板
# 被动端（装在六足机器人顶部）：底板（带定心锥唇、2 个防转键）+ 立柱 + 蘑菇头（中心穿 M6 钢螺栓承拉）
#
# 对接：无人机下降 → 喇叭把蘑菇头导到中心（±42 mm 容差）→ 防转键进入喇叭口缺口（偏航 ±7°）
#      → 蘑菇头顶开锁舌，过了最大直径后锁舌被弹簧推回卡住（被动捕获，像门锁斜舌）
#      → 舵机把凸轮环转到“锁定”，锁舌不能再退（像门锁反锁）；锁舌顶面 15° 锥面把蘑菇头往上拉紧（像机床拉钉）
# 分离：凸轮环转到“打开”，把锁舌拉回，被动端自由脱开。
#
# 用法：python udi1.py [输出目录]   默认输出到本文件上一级（dock/）：
#   stl/*.stl        打印件（每种一个，锁舌打印 3 个）
#   step/*.step      可编辑的 STEP，step/udi1_assembly.step 为锁定状态装配
#   build/           预览渲染用的中间文件（不提交）
# 单位 mm，z 轴向上；对接面 z = 0（被动端底板上表面 = 喇叭口下沿）。
import json, math, os, sys
import cadquery as cq
from shapely.geometry import Polygon, Point, MultiPoint, LineString
from shapely.ops import unary_union

# ———————————— 参数 ————————————
P = {
    # 导向喇叭（主动端）
    'mouth_r': 60.0,      # 喇叭口内半径；捕获容差 = mouth_r − head_r = ±42 mm
    'rim_r': 68.0,        # 喇叭口下沿外半径：r 60~68 的环面压在被动端底板上（轴向承压面）
    'bore_r': 19.0,       # 喉部内孔半径
    'body_r': 54.0,       # 壳体外壁半径
    'flange_r': 64.0, 'skirt_t': 3.0,  # 上部法兰与围挡（把凸轮环罩住）
    # 锁舌（3 个，120° 均布）
    'bolt_w': 12.0, 'bolt_h': 10.0, 'bolt_len': 30.0,
    'bolt_z0': 42.3,      # 锁舌底面高度（滑槽 42.0~52.6，上下各 0.3 间隙）
    'wedge': 15.0,        # 锁舌顶面 / 蘑菇头下表面的锥角（°）：小于摩擦角 → 受拉不会把锁舌推回；锁舌前进时把蘑菇头往上提 → 预紧
    'bevel': 4.0,         # 鼻端下方 45° 倒角（捕获时被蘑菇头顶开）
    'nose_ext': 11.5,     # 鼻尖半径：全伸出（无蘑菇头时）
    'nose_seat': 13.0,    #           名义贴合
    'nose_lockmax': 14.0, #           锁定时允许的最大值（吸收打印误差：蘑菇头高度容差 −0.40 / +0.27 mm）
    'nose_ret': 19.5,     #           全缩回（让开蘑菇头）
    'pin_s': 17.0,        # 拨销离鼻尖的距离
    'pin_d': 3.0, 'pin_hole_depth': 10.0, 'pin_len': 18.0,
    'spring_d': 7.0, 'spring_depth': 10.0,
    'clr': 0.25,          # 滑动配合单边间隙
    # 被动端
    'head_r': 18.0, 'neck_r': 10.0, 'head_land': 4.0, 'peg_top': 64.0,
    'plate_r': 70.0, 'plate_t': 10.0,
    'lip_r0': 54.0, 'lip_h': 4.0, 'lip_gap': 0.2,   # 定心锥唇：与喇叭 45° 内壁贴合（法向间隙 0.2），承担横向载荷
    'mount_r': 46.0, 'mount_n': 4,                  # 接六足机器人：4×M4，Ø92 圆周
    'key_az': (0.0, 180.0), 'key_r': (61.0, 67.5), 'key_w': 8.0, 'key_h': 10.0,  # 防转键
    # 凸轮环 + 齿轮（模数 1.5；环上扇形齿按 64 齿、节圆半径 48；舵机小齿轮 24 齿、节圆半径 18；速比 2.67）
    'ring_z0': 56.3, 'ring_t': 5.0, 'ring_ri': 24.0, 'ring_ro': 45.0, 'hub_r': 23.5,
    'gear_m': 1.5, 'gear_Nr': 64, 'gear_Np': 24, 'servo_az': 60.0, 'sector': (2.0, 72.0),
    # 凸轮环工位（转角，度）：锁定 0~4 | 解锁坡 4~14 | 就绪 14~24（锁舌可被顶开 → 被动捕获）| 退舌坡 24~42 | 打开 42~46
    'cam': (4.0, 14.0, 24.0, 42.0, 46.0),
    'th_lock': 2.0, 'th_ready': 19.0, 'th_open': 44.0,
    # 顶板（接无人机）
    'top_z0': 61.6, 'top_t': 10.0, 'top_r': 66.0, 'pocket_z': 68.4,
    'boss_r': 58.0, 'boss_az': (0, 120, 180, 240, 300),
    # 舵机（MG996R / DS3218 等标准舵机）：机身 40.5×20，输出轴离一端 10；安装耳下表面到机壳底 26.9、到机壳顶 11.5
    'servo_len': 40.5, 'servo_w': 20.0, 'servo_axis_off': 10.0,
    'servo_below_ear': 26.9, 'servo_above_ear': 11.5, 'servo_spline': 4.0,
    'servo_ear_len': 7.0, 'servo_ear_t': 2.5, 'servo_hole_dx': 49.5, 'servo_hole_dy': 10.0,
    'horn_d': 25.0, 'horn_t': 2.0,                     # 圆盘舵盘
    'pinion_z0': 54.3, 'pinion_t': 6.5, 'horn_recess': 2.6,
    'pod_x': (-21.6, 44.0), 'pod_y': 13.0,             # 舵机舱外形（舵机坐标系）
}
TAN = math.tan(math.radians(P['wedge']))
BOLT_AZ = (0.0, 120.0, 240.0)
P['ring_z1'] = P['ring_z0'] + P['ring_t']
P['gear_rp'] = P['gear_m'] * P['gear_Nr'] / 2
P['pin_rp'] = P['gear_m'] * P['gear_Np'] / 2
P['servo_r'] = P['gear_rp'] + P['pin_rp']          # 舵机轴到中心 = 齿轮中心距 66
# 舵机高度链：小齿轮底面 → 舵盘顶面 → 花键端 → 机壳顶 → 安装耳 → 机壳底
HORN_TOP = P['pinion_z0'] + P['horn_recess']
SPLINE_END = HORN_TOP - 0.5
CASE_TOP = SPLINE_END - P['servo_spline']
SHELF = CASE_TOP - P['servo_above_ear']             # 安装耳下表面 = 舵机舱托架顶面
CASE_BOT = SHELF - P['servo_below_ear']
# 蘑菇头下表面（与锁舌顶面同一个锥面）：z_h(r) = Z_H0 + r·tan(锥角)；名义贴合时锁舌鼻尖在 nose_seat
Z_TIP = P['bolt_z0'] + P['bolt_h'] - 6.0 * TAN     # 鼻尖处锁舌顶面高度（楔面径向长 6）
Z_H0 = Z_TIP - P['nose_seat'] * TAN
Z_NECK = Z_H0 + P['neck_r'] * TAN                  # 立柱顶面 = 蘑菇头下表面最低处
Z_HEAD_EDGE = Z_H0 + P['head_r'] * TAN


def revolve(profile):
    """profile: [(r, z)] 闭合轮廓 → 绕 z 轴旋转体"""
    return cq.Workplane('XZ').polyline(profile).close().revolve(360, (0, 0, 0), (0, 1, 0))


def pts_of(poly, tol=0.004):
    poly = poly.simplify(tol, preserve_topology=True)
    return list(poly.exterior.coords)[:-1]


def prism(poly2d, z0, z1):
    """xy 平面多边形（shapely 或点列）沿 z 拉伸"""
    pts = pts_of(poly2d) if hasattr(poly2d, 'exterior') else poly2d
    return cq.Workplane('XY').workplane(offset=z0).polyline(pts).close().extrude(z1 - z0)


def cyl(x, y, r, z0, z1):
    return cq.Workplane('XY').workplane(offset=z0).center(x, y).circle(r).extrude(z1 - z0)


def rot_z(shape, deg):
    return shape.rotate((0, 0, 0), (0, 0, 1), deg)


def polar(r, deg):
    a = math.radians(deg)
    return (r * math.cos(a), r * math.sin(a))


# ———————————— 渐开线齿轮 ————————————
def gear_outline(m, N, alpha=20.0, backlash=0.2, steps=6):
    rp = m * N / 2
    a = math.radians(alpha)
    rb, ra, rf = rp * math.cos(a), rp + m, rp - 1.25 * m
    inv = lambda x: math.tan(x) - x
    psi_p = (math.pi * m / 2 - backlash) / (2 * rp)
    psi = lambda r: psi_p + inv(a) - inv(math.acos(min(1.0, rb / r)))
    r0 = max(rb, rf)
    flank = [r0 + (ra - r0) * (i / steps) ** 1.3 for i in range(steps + 1)]
    pts = []
    for k in range(N):
        c = 2 * math.pi * k / N
        left = [(r, c - psi(r)) for r in flank]
        right = [(r, c + psi(r)) for r in reversed(flank)]
        if rf < rb:
            left = [(rf, c - psi(rb))] + left
            right = right + [(rf, c + psi(rb))]
        pts += [(r * math.cos(t), r * math.sin(t)) for r, t in left + right]
    return Polygon(pts)


def pinion_angle(th):
    """凸轮环转 th（度，逆时针）时小齿轮的自转角（度），保证齿与齿槽对上"""
    pitch_r = 360.0 / P['gear_Nr']
    k = round(P['servo_az'] / pitch_r)
    th0 = P['servo_az'] - k * pitch_r                    # 环上某个齿正对小齿轮的环转角
    psi0 = 180.0 + P['servo_az'] + 180.0 / P['gear_Np']  # 此时小齿轮的一个齿槽正对环中心
    return psi0 - (th - th0) * P['gear_Nr'] / P['gear_Np']


# ———————————— 舵机坐标系 ————————————
def servo_frame():
    """原点在舵机输出轴（中心距 servo_r，方位 servo_az），x 沿切向（逆时针），y 沿径向向外"""
    az = math.radians(P['servo_az'])
    o = (P['servo_r'] * math.cos(az), P['servo_r'] * math.sin(az))
    return o, (-math.sin(az), math.cos(az)), (math.cos(az), math.sin(az))


def servo_xy(x, y):
    o, ex, ey = servo_frame()
    return (o[0] + x * ex[0] + y * ey[0], o[1] + x * ex[1] + y * ey[1])


def servo_box(x0, x1, y0, y1, z0, z1):
    return prism([servo_xy(x0, y0), servo_xy(x1, y0), servo_xy(x1, y1), servo_xy(x0, y1)], z0, z1)


def pod_outline():
    """舵机舱外形：舵机 + 小齿轮外加壁厚，和壳体外壁取凸包，圆滑并入壳体"""
    o, _, _ = servo_frame()
    (x0, x1), y = P['pod_x'], P['pod_y']
    pts = [servo_xy(x, yy) for x in (x0, x1) for yy in (-y, y)]
    pts += [(o[0] + 23.4 * math.cos(2 * math.pi * i / 48), o[1] + 23.4 * math.sin(2 * math.pi * i / 48)) for i in range(48)]
    angs = [math.degrees(math.atan2(p[1], p[0])) for p in pts]
    a0, a1 = min(angs) - 3, max(angs) + 3
    pts += [polar(52.0, a0 + (a1 - a0) * i / 40) for i in range(41)]
    return MultiPoint(pts).convex_hull


# ———————————— 被动端（六足机器人顶部） ————————————
def key_solid(az, grow=0.0, flare=0.0, r_in=None, r_out=None, h=None):
    """防转键截面（切向 t × 高度 z），沿径向拉伸。grow/flare 用于生成喇叭口上的缺口。"""
    hw = P['key_w'] / 2 + grow
    h = P['key_h'] if h is None else h
    r0 = P['key_r'][0] if r_in is None else r_in
    r1 = P['key_r'][1] if r_out is None else r_out
    if flare > 0:
        sec = [(-hw - flare, -1), (hw + flare, -1), (hw + flare, 0), (hw, flare), (hw, h), (-hw, h), (-hw, flare), (-hw - flare, 0)]
    else:
        sec = [(-hw, -1), (hw, -1), (hw, h - 3), (1, h), (-1, h), (-hw, h - 3)]
    k = cq.Workplane('YZ').workplane(offset=r0).polyline(sec).close().extrude(r1 - r0)
    return rot_z(k, az)


def passive_base():
    """底板 + 定心锥唇 + 立柱 + 2 个防转键（一体打印，底板贴床）。中心穿 M6×65 螺栓，底面六角槽放 M6 螺母。"""
    r, t, nr = P['plate_r'], P['plate_t'], P['neck_r']
    lo = P['mouth_r'] - P['lip_gap'] * math.sqrt(2)   # 锥唇外缘：喇叭内壁往里让 0.2 法向间隙
    prof = [(0, -t), (r, -t), (r, 0), (lo, 0), (lo - P['lip_h'], P['lip_h']), (P['lip_r0'], P['lip_h']), (P['lip_r0'], 0),
            (nr + 3, 0), (nr, 3), (nr, Z_NECK), (0, Z_NECK)]
    body = revolve(prof)
    for az in P['key_az']:
        body = body.union(key_solid(az))
    body = body.cut(cyl(0, 0, 3.3, -t - 1, Z_NECK + 1))
    body = body.cut(cq.Workplane('XY').workplane(offset=-t - 1).polygon(6, 10.2 / math.cos(math.pi / 6)).extrude(t - 0.5))  # 螺母槽，顶到 z −1.5
    for k in range(P['mount_n']):
        x, y = polar(P['mount_r'], 45 + 360 / P['mount_n'] * k)
        body = body.cut(cyl(x, y, 2.25, -t - 1, 1))
        body = body.cut(cyl(x, y, 4.25, -4.5, 1))
    for k in range(6):  # 减重孔
        x, y = polar(30, 30 + 60 * k)
        body = body.cut(cyl(x, y, 6, -t - 1, 1))
    return body


def passive_head():
    """蘑菇头：下表面是 15° 锥面（外高内低，与锁舌顶面贴合），上部 45° 导入锥；顶面沉孔放 M6 螺栓头和垫圈。倒过来打印。"""
    hr, nr, top = P['head_r'], P['neck_r'], P['peg_top']
    z_land = Z_HEAD_EDGE + P['head_land']
    r_top = hr - (top - z_land)
    head = revolve([(0, Z_NECK), (nr, Z_NECK), (hr, Z_HEAD_EDGE), (hr, z_land), (r_top, top), (0, top)])
    head = head.cut(cyl(0, 0, 3.3, Z_NECK - 1, top + 1))
    head = head.cut(cyl(0, 0, 6.6, top - 7.6, top + 1))  # Ø12 垫圈 + M6 内六角头
    return head


# ———————————— 主动端（无人机腹部） ————————————
def funnel_void():
    m, b = P['mouth_r'], P['bore_r']
    return revolve([(0, -1), (m + 1, -1), (m, 0), (b, m - b), (b, P['top_z0'] + 1), (0, P['top_z0'] + 1)])


def housing():
    """壳体：导向喇叭 + 喉部 + 3 条锁舌滑槽 + 拨销槽 + 凸轮环轴颈 + 围挡 + 舵机舱 + 螺柱。喇叭口朝下打印，45° 内壁无需支撑。"""
    m, rim, b, R, Rf = P['mouth_r'], P['rim_r'], P['bore_r'], P['body_r'], P['flange_r']
    zc = P['bolt_z0'] - 0.3          # 滑槽底
    zch = zc + P['bolt_h'] + 0.6     # 滑槽顶
    zt = P['ring_z0'] - 0.3          # 壳体顶面（凸轮环坐在上面）
    prof = [(m, 0), (rim, 0), (rim, 3), (R, 3 + rim - R), (R, zc), (Rf, zc + Rf - R), (Rf, P['top_z0']),
            (Rf - P['skirt_t'], P['top_z0']), (Rf - P['skirt_t'], zt), (P['hub_r'], zt), (P['hub_r'], P['ring_z1']),
            (b, P['ring_z1']), (b, m - b)]
    h = revolve(prof)
    h = h.union(prism(pod_outline(), 0, P['top_z0']))
    for az in P['boss_az']:
        x, y = polar(P['boss_r'], az)
        h = h.union(cyl(x, y, 4.5, zt - 4, P['top_z0']))
    # 掏空：喇叭/喉部、凸轮环腔
    h = h.cut(funnel_void())
    h = h.cut(revolve([(P['hub_r'], zt), (50.5, zt), (50.5, P['top_z0'] + 1), (P['hub_r'], P['top_z0'] + 1)]))
    for az in P['boss_az']:  # M3 热熔螺母孔 Ø4.0 深 7
        x, y = polar(P['boss_r'], az)
        h = h.cut(cyl(x, y, 2.0, P['top_z0'] - 7, P['top_z0'] + 1))
    for az in BOLT_AZ:
        r_in, r_out = b - 1, 50.0
        ch = cq.Workplane('XY').workplane(offset=zc).center((r_in + r_out) / 2, 0).rect(r_out - r_in, P['bolt_w'] + 2 * P['clr']).extrude(zch - zc)
        h = h.cut(rot_z(ch, az))
        r_lo = P['nose_ext'] + P['pin_s'] - P['pin_d'] / 2 - 0.4
        r_hi = P['nose_ret'] + P['pin_s'] + P['pin_d'] / 2 + 0.4
        slot = cq.Workplane('XY').workplane(offset=zch - 0.1).center((r_lo + r_hi) / 2, 0).rect(r_hi - r_lo, P['pin_d'] + 0.5).extrude(zt - zch + 0.2)
        h = h.cut(rot_z(slot, az))
        seat = cq.Workplane('YZ').workplane(offset=r_out - 1).center(0, zc + 0.3 + P['bolt_h'] / 2).circle(P['spring_d'] / 2).extrude(2.0)
        h = h.cut(rot_z(seat, az))
    # 舵机舱：机身、安装耳、小齿轮让位、走线
    a, L, w = P['servo_axis_off'], P['servo_len'], P['servo_w']
    e = P['servo_ear_len']
    h = h.cut(servo_box(-a - 0.6, L - a + 0.6, -w / 2 - 0.6, w / 2 + 0.6, CASE_BOT - 2, P['top_z0'] + 1))
    h = h.cut(servo_box(-a - e - 0.6, L - a + e + 0.6, -w / 2 - 0.6, w / 2 + 0.6, SHELF, P['top_z0'] + 1))
    o, _, _ = servo_frame()
    h = h.cut(cyl(o[0], o[1], P['pin_rp'] + P['gear_m'] + 1.5, P['pinion_z0'] - 1.3, P['top_z0'] + 1))
    xc = L - a + e + 0.9                                       # 走线竖槽（舵机远端）
    h = h.cut(servo_box(xc, xc + 3.0, -4, 4, CASE_BOT - 2, P['top_z0'] + 1))
    h = h.cut(servo_box(L - a, xc + 1, -4, 4, CASE_BOT - 2, CASE_BOT + 6))
    xm = L / 2 - a                                             # 安装耳孔：M3 自攻（Ø2.8 深 10）
    for dx in (-P['servo_hole_dx'] / 2, P['servo_hole_dx'] / 2):
        for dy in (-P['servo_hole_dy'] / 2, P['servo_hole_dy'] / 2):
            x, y = servo_xy(xm + dx, dy)
            h = h.cut(cyl(x, y, 1.4, SHELF - 10, SHELF + 1))
    # 喇叭口下沿的防转键缺口（带 45° 导入）
    for az in P['key_az']:
        h = h.cut(key_solid(az, grow=0.4, flare=4.0, r_in=P['key_r'][0] - 0.8, r_out=rim + 2, h=P['key_h'] + 0.6))
    return h


def bolt():
    """锁舌（局部坐标：x = 离鼻尖的径向距离，z = 离底面高度，宽度方向居中）。
    鼻端下方 45° 倒角（被顶开），鼻端顶部是与蘑菇头下表面相同的 15° 内凹锥面（面接触），竖直拨销孔，尾部弹簧孔。"""
    L, H, w = P['bolt_len'], P['bolt_h'], P['bolt_w']
    prof = [(P['bevel'], 0), (L, 0), (L, H), (0, H), (0, P['bevel'])]
    b = cq.Workplane('XZ').polyline(prof).close().extrude(w / 2, both=True)
    big = 90.0
    cone = revolve([(0, Z_H0), (big, Z_H0 + big * TAN), (big, Z_H0 + big * TAN + 40), (0, Z_H0 + big * TAN + 40)])
    b = b.cut(cone.translate((-P['nose_seat'], 0, -P['bolt_z0'])))
    z0 = H - P['pin_hole_depth']
    b = b.cut(cyl(P['pin_s'], 0, P['pin_d'] / 2 - 0.05, z0 if z0 > 0 else -1, H + 1))   # Ø2.9：Ø3 销压入；贯穿孔，销底与锁舌底面齐平
    b = b.cut(cq.Workplane('YZ').workplane(offset=L - P['spring_depth']).center(0, H / 2).circle(P['spring_d'] / 2).extrude(P['spring_depth'] + 1))
    return b


def cam_bounds(th):
    """凸轮环转角 th 时允许的拨销半径范围"""
    s = P['pin_s']
    r_ext, r_lock, r_ret = P['nose_ext'] + s, P['nose_lockmax'] + s, P['nose_ret'] + s
    c1, c2, c3, c4, _ = P['cam']
    lerp = lambda a, b, u: a + (b - a) * min(1.0, max(0.0, u))
    if th <= c1:
        return r_ext, r_lock
    if th < c2:
        return r_ext, lerp(r_lock, r_ret, (th - c1) / (c2 - c1))
    if th <= c3:
        return r_ext, r_ret
    if th < c4:
        return lerp(r_ext, r_ret, (th - c3) / (c4 - c3)), r_ret
    return r_ret, r_ret


def cam_slot_region(az_pin):
    """拨销槽（环坐标系）：环转角 th 时拨销在环坐标的方位 = az_pin − th"""
    end = P['cam'][-1]
    ths = [-1 + 0.5 * i for i in range(int((end + 2) / 0.5) + 1)]
    outer = [polar(cam_bounds(t)[1], az_pin - t) for t in ths]
    inner = [polar(cam_bounds(t)[0], az_pin - t) for t in ths]
    # 两条边界线也并进来：打开工位上下界重合（宽度为 0），只靠多边形会被 buffer(0) 丢掉
    path = unary_union([Polygon(outer + inner[::-1]).buffer(0), LineString(outer), LineString(inner)])
    return path.buffer(P['pin_d'] / 2 + P['clr'], quad_segs=10)


def cam_ring():
    """凸轮环：内孔套在壳体轴颈上转动；3 条成形槽控制锁舌；外缘一段扇形齿与舵机小齿轮啮合。平放打印。"""
    g = gear_outline(P['gear_m'], P['gear_Nr'])
    a0, a1 = P['sector']
    wedge = Polygon([(0, 0)] + [polar(80, a0 + (a1 - a0) * i / 40) for i in range(41)])
    teeth = g.intersection(wedge).difference(Point(0, 0).buffer(P['ring_ro'] - 1.0, quad_segs=64))
    wp = cq.Workplane('XY').circle(P['ring_ro']).extrude(P['ring_t'])
    for poly in getattr(teeth, 'geoms', [teeth]):
        wp = wp.union(prism(poly, 0, P['ring_t']))
    wp = wp.cut(cyl(0, 0, P['ring_ri'], -1, P['ring_t'] + 1))
    for az in BOLT_AZ:
        wp = wp.cut(prism(cam_slot_region(az), -1, P['ring_t'] + 1))
    # 刻线：环坐标 0° 外缘一个小 V 口（装配和标定时看角度用）
    wp = wp.cut(prism([polar(P['ring_ro'] + 1, -2), polar(P['ring_ro'] - 2, 0), polar(P['ring_ro'] + 1, 2)], -1, P['ring_t'] + 1))
    return wp


def pinion():
    """舵机小齿轮（24 齿）：底面凹槽套住舵机自带的圆盘舵盘，用舵盘螺丝固定（4 个 Ø1.8 引孔，按舵盘孔位配钻）。"""
    wp = prism(gear_outline(P['gear_m'], P['gear_Np']), 0, P['pinion_t'])
    wp = wp.cut(cyl(0, 0, P['horn_d'] / 2 + 0.3, -1, P['horn_recess']))
    wp = wp.cut(cyl(0, 0, 1.7, -1, P['pinion_t'] + 1))
    wp = wp.cut(cyl(0, 0, 3.0, P['pinion_t'] - 2.0, P['pinion_t'] + 1))
    for k in range(4):
        x, y = polar(8.0, 45 + 90 * k)
        wp = wp.cut(cyl(x, y, 0.9, -1, P['pinion_t'] + 1))
    return wp


def top_plate():
    """顶板：盖住凸轮环、小齿轮和舵机舱；喉部顶上开限位开关槽（可选）；上面 4 个 M4 热熔螺母接无人机。倒过来打印。"""
    z0, t = P['top_z0'], P['top_t']
    outline = unary_union([Point(0, 0).buffer(P['top_r'], quad_segs=64), pod_outline()]).buffer(6, quad_segs=8).buffer(-6, quad_segs=8)
    tp = prism(outline, z0, z0 + t)
    tp = tp.cut(cyl(0, 0, P['bore_r'] + 0.3, z0 - 1, P['pocket_z']))                                          # 喉部延伸
    tp = tp.cut(cq.Workplane('XY').workplane(offset=P['pocket_z'] - 1).rect(13.0, 6.5).extrude(t))           # 限位开关槽
    for k in (-1, 1):
        tp = tp.cut(cyl(11.0 * k, 0, 1.6, P['pocket_z'] - 1, z0 + t + 1))
    for az in P['boss_az']:
        x, y = polar(P['boss_r'], az)
        tp = tp.cut(cyl(x, y, 1.7, z0 - 1, z0 + t + 1))
        tp = tp.cut(cyl(x, y, 3.25, z0 + t - 3.4, z0 + t + 1))
    for x, y in [(40, 40), (-40, 40), (-40, -40), (40, -40)]:  # 接无人机：M4 热熔螺母（Ø5.6 深 8，从上面压入）
        tp = tp.cut(cyl(x, y, 2.8, z0 + t - 8, z0 + t + 1))
    xc = P['servo_len'] - P['servo_axis_off'] + P['servo_ear_len'] + 0.9
    tp = tp.cut(servo_box(xc - 0.3, xc + 3.3, -4.3, 4.3, z0 - 1, z0 + t + 1))                                # 舵机线出口
    return tp


# ———————————— 预览用的非打印件 ————————————
def dummy_servo():
    a, L, w, e = P['servo_axis_off'], P['servo_len'], P['servo_w'], P['servo_ear_len']
    s = servo_box(-a, L - a, -w / 2, w / 2, CASE_BOT, CASE_TOP)
    s = s.union(servo_box(-a - e, L - a + e, -w / 2, w / 2, SHELF, SHELF + P['servo_ear_t']))
    o, _, _ = servo_frame()
    s = s.union(cyl(o[0], o[1], 3.0, CASE_TOP, SPLINE_END))
    s = s.union(cyl(o[0], o[1], 5.5, CASE_TOP + 0.5, HORN_TOP - P['horn_t']))
    s = s.union(cyl(o[0], o[1], P['horn_d'] / 2, HORN_TOP - P['horn_t'], HORN_TOP))
    return s


def dummy_m6():
    top = P['peg_top']
    b = cyl(0, 0, 5.0, top - 6.0, top)
    b = b.union(cyl(0, 0, 6.0, top - 7.6, top - 6.0))
    b = b.union(cyl(0, 0, 3.0, top - 7.6 - 65.0, top - 7.6))
    b = b.union(cq.Workplane('XY').workplane(offset=-6.5).polygon(6, 10.0 / math.cos(math.pi / 6)).extrude(5.0))
    return b


def dummy_pin():
    return cyl(0, 0, P['pin_d'] / 2, 0, P['pin_len'])


def dummy_spring(length):
    """压簧示意：一串小环"""
    n, s = 9, None
    for i in range(n):
        c = cq.Workplane('YZ').workplane(offset=i * length / n).circle(3.0).circle(2.3).extrude(length / n * 0.5)
        s = c if s is None else s.union(c)
    return s


# ———————————— 装配 ————————————
STATES = {  # 凸轮环转角、锁舌鼻尖半径、被动端相对锁定位置的高度（None = 不放被动端）
    'locked': dict(th=P['th_lock'], nose=P['nose_seat'], peg_dz=0.0),
    'ready': dict(th=P['th_ready'], nose=P['nose_ext'], peg_dz=None),
    'open': dict(th=P['th_open'], nose=P['nose_ret'], peg_dz=-30.0),
}


def placed(parts, state):
    """返回 {名称: 实体}：某个工位下所有零件的世界坐标位置"""
    st = STATES[state]
    out = {'housing': parts['housing'], 'top_plate': parts['top_plate'],
           'cam_ring': rot_z(parts['cam_ring'].translate((0, 0, P['ring_z0'])), st['th'])}
    o, _, _ = servo_frame()
    out['pinion'] = parts['pinion'].rotate((0, 0, 0), (0, 0, 1), pinion_angle(st['th'])).translate((o[0], o[1], P['pinion_z0']))
    for i, az in enumerate(BOLT_AZ):
        out[f'latch_bolt_{i}'] = rot_z(parts['latch_bolt'].translate((st['nose'], 0, P['bolt_z0'])), az)
        pin = parts['_pin'].translate((st['nose'] + P['pin_s'], 0, P['bolt_z0'] + P['bolt_h'] - P['pin_hole_depth']))
        out[f'pin_{i}'] = rot_z(pin, az)
        tail = st['nose'] + P['bolt_len'] - P['spring_depth']
        out[f'spring_{i}'] = rot_z(dummy_spring(51.0 - tail).translate((tail, 0, P['bolt_z0'] + P['bolt_h'] / 2)), az)
    out['servo'] = parts['_servo']
    if st['peg_dz'] is not None:
        dz = st['peg_dz']
        out['passive_base'] = parts['passive_base'].translate((0, 0, dz))
        out['passive_head'] = parts['passive_head'].translate((0, 0, dz))
        out['m6'] = parts['_m6'].translate((0, 0, dz))
    return out


def build_parts():
    return {
        'passive_base': passive_base(), 'passive_head': passive_head(), 'housing': housing(),
        'latch_bolt': bolt(), 'cam_ring': cam_ring(), 'pinion': pinion(), 'top_plate': top_plate(),
        '_servo': dummy_servo(), '_m6': dummy_m6(), '_pin': dummy_pin(),
    }


PRINT = {  # 打印件：数量、建议打印朝向、建议材料
    'housing': (1, '喇叭口朝下贴床；45° 内壁、法兰下 45° 斜面都不用支撑', 'PETG'),
    'top_plate': (1, '上表面朝下贴床', 'PETG'),
    'cam_ring': (1, '平放', 'PETG'),
    'pinion': (1, '平放，舵盘凹槽朝上', 'PETG / PA'),
    'latch_bolt': (3, '侧放（12 mm 宽度方向竖直），层纹平行于受力面', 'PETG / PA-CF'),
    'passive_base': (1, '底面贴床，立柱朝上', 'PETG'),
    'passive_head': (1, '倒放：顶面贴床', 'PETG / PA-CF'),
}
COLORS = {'housing': (0.92, 0.91, 0.89), 'top_plate': (0.92, 0.91, 0.89), 'cam_ring': (0.95, 0.42, 0.12),
          'pinion': (0.95, 0.42, 0.12), 'latch_bolt': (0.16, 0.16, 0.18), 'passive_base': (0.92, 0.91, 0.89),
          'passive_head': (0.16, 0.16, 0.18), 'pin': (0.7, 0.72, 0.75), 'spring': (0.7, 0.72, 0.75),
          'servo': (0.1, 0.1, 0.12), 'm6': (0.7, 0.72, 0.75)}


def color_key(name):
    for k in COLORS:
        if name.startswith(k):
            return k
    return 'housing'


def print_mass(solid, walls=1.8, infill=0.35, rho=1.27):
    """粗估打印质量：外壳（表面积 × 壁厚）+ 内部填充"""
    V, A = solid.Volume(), solid.Area()
    shell = min(V, A * walls / 2)
    return (shell + infill * (V - shell)) * rho / 1000


PRINT_ROT = {  # STL 按打印朝向导出：(旋转轴, 角度)；STEP 仍是装配坐标
    'top_plate': ((1, 0, 0), 180),      # 上表面朝下
    'pinion': ((1, 0, 0), 180),         # 舵盘凹槽朝上
    'latch_bolt': ((1, 0, 0), 90),      # 侧放，宽度方向竖直
    'passive_head': ((1, 0, 0), 180),   # 顶面朝下
}


def print_pose(name, wp):
    """摆成建议的打印朝向，底面落在 z=0，XY 居中"""
    if name in PRINT_ROT:
        axis, ang = PRINT_ROT[name]
        wp = wp.rotate((0, 0, 0), axis, ang)
    bb = wp.val().BoundingBox()
    return wp.translate((-(bb.xmin + bb.xmax) / 2, -(bb.ymin + bb.ymax) / 2, -bb.zmin))


def export(outdir):
    for d in ('stl', 'step', 'build'):
        os.makedirs(os.path.join(outdir, d), exist_ok=True)
    parts = build_parts()
    stats = {}
    for name, (qty, orient, mat) in PRINT.items():
        wp = parts[name]
        solid = wp.val()
        cq.exporters.export(print_pose(name, wp), os.path.join(outdir, 'stl', f'{name}.stl'), tolerance=0.02, angularTolerance=0.1)
        cq.exporters.export(wp, os.path.join(outdir, 'step', f'{name}.step'))
        bb = solid.BoundingBox()
        stats[name] = dict(qty=qty, volume_cm3=round(solid.Volume() / 1000, 1), size_mm=[round(bb.xlen, 1), round(bb.ylen, 1), round(bb.zlen, 1)],
                           mass_g=round(print_mass(solid)), valid=solid.isValid(), orient=orient, material=mat)
    asm = cq.Assembly(name='UDI-1_locked')
    for name, shape in placed(parts, 'locked').items():
        if name.startswith('spring'):
            continue
        asm.add(shape, name=name, color=cq.Color(*COLORS[color_key(name)]))
    asm.export(os.path.join(outdir, 'step', 'udi1_assembly.step'))
    # 预览渲染用：三个工位的零件（世界坐标）
    for state in STATES:
        d = os.path.join(outdir, 'build', state)
        os.makedirs(d, exist_ok=True)
        manifest = {}
        for name, shape in placed(parts, state).items():
            cq.exporters.export(shape, os.path.join(d, f'{name}.stl'), tolerance=0.03, angularTolerance=0.15)
            manifest[name] = color_key(name)
        with open(os.path.join(d, 'manifest.json'), 'w') as f:
            json.dump(manifest, f)
    info = dict(params=P, z=dict(tip=Z_TIP, neck=Z_NECK, head_edge=Z_HEAD_EDGE, shelf=SHELF, case_bot=CASE_BOT),
                states=STATES, stats=stats, colors=COLORS)
    with open(os.path.join(outdir, 'build', 'parts.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    return stats


if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
    s = export(out)
    tot = 0
    for k, v in s.items():
        print(f'{k:14s} {v}')
        tot += v['mass_g'] * v['qty']
    print(f'打印件总质量约 {tot:.0f} g')
    print(f'Z_TIP={Z_TIP:.2f} Z_NECK={Z_NECK:.2f} Z_HEAD_EDGE={Z_HEAD_EDGE:.2f} SHELF={SHELF:.2f} CASE_BOT={CASE_BOT:.2f}')
