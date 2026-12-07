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
    'bolt_z0': 42.3,      # 锁舌底面高度（滑槽底 42.0，留 0.3 间隙）
    # 滑槽顶做成 45° 斜顶（免支撑打印）：两侧竖壁到 51.0，再 45° 斜上到 55.0，中间 4.5 mm 宽的平顶；锁舌上面两条长边配 45° 倒角
    'roof_flat': 55.0, 'roof_y': 2.25,
    'wedge': 15.0,        # 锁舌顶面 / 蘑菇头下表面的锥角（°）：小于摩擦角 → 受拉不会把锁舌推回；锁舌前进时把蘑菇头往上提 → 预紧
    'bevel': 4.0,         # 鼻端下方 45° 倒角（捕获时被蘑菇头顶开）
    'nose_ext': 11.5,     # 鼻尖半径：全伸出（无蘑菇头时）
    'nose_seat': 13.0,    #           名义贴合
    'nose_lockmax': 14.0, #           锁定时允许的最大值（吸收打印误差：蘑菇头高度容差 −0.40 / +0.27 mm）
    'nose_ret': 19.5,     #           全缩回（让开蘑菇头）
    'pin_s': 17.0,        # 拨销离鼻尖的距离
    # 拨销：304 不锈钢圆头圆柱销 M3×18（Ø3，总长 18，一头半球圆头）。锁舌上是 9 mm 深的盲孔（底留 1 mm），
    # 销压到底时圆头顶正好和凸轮环上表面齐平。锁舌侧放打印时这个孔是横的，所以做成 Ø3.2 水滴形孔（尖朝上，不塌顶）
    'pin_d': 3.0, 'pin_hole_d': 3.2, 'pin_hole_depth': 9.0, 'pin_len': 18.0, 'pin_dome': 1.5,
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
    # 舵机：DSSERVO RDS3218 双轴（用户的实物，图纸和厂家 STEP 一致）：机身 39.82×20.09×40，没有安装耳；
    # 输出轴离一端 10；机壳上下两端各有 Ø13×1.5 凸台；输出花键顶高出机壳顶 5.4；后轴 Ø6 伸出下凸台 4.2；
    # 出线护套在输出轴那一端的端面，宽 8.8、高 3.8、离机壳底 6.8~10.6；线从端面弯过来最少要 8 mm（用户实测）
    'servo_len': 40.0, 'servo_w': 20.1, 'servo_h': 40.0, 'servo_axis_off': 10.0,
    'servo_boss_d': 13.0, 'servo_boss_h': 1.5, 'servo_spline': 5.4, 'servo_rear': 4.2, 'servo_rear_d': 6.0,
    'grommet': (8.8, 3.8, 3.0, 8.7),      # 出线护套：宽、高、伸出端面长度、中心离机壳底
    'cable_bend': 8.0, 'cable_w': 4.0, 'cable_t': 1.4,   # 三芯扁线
    'cable_bay': 10.5,                    # 出线弯折区长度（离端面）：用户实测线弯到最短要 8，再留 2.5 给线拧转
    'cable_floor': 2.0,                   # 弯折区和走线缝的底面在护套下沿以下 2 mm（不挖到舱底，免得削薄喇叭壁）
    'servo_clr': 0.3,                     # 舵机舱单边间隙
    'cable_gap': 2.6,                     # 舵机内侧（朝喇叭中心）的走线缝宽
    'cable_rise': (20.0, 24.0),           # 线在这一段竖直往上，从顶板走线孔出去（离输出轴 > 21，避开小齿轮）
    'cable_hole': (11.0, 6.0),            # 顶板走线孔（舵机坐标系 x 向 × y 向）：舵机插头约 8 × 3–4，留够余量
    # 舵盘：Ø20 金属圆盘，4×M3 螺纹孔在 Ø14 圆上（用户实测）；盘厚 2、轮毂 Ø9×2.8、中心隔板厚 1（按厂家 STEP）
    'horn_d': 20.0, 'horn_t': 2.0, 'horn_hub_d': 9.0, 'horn_hub_h': 2.8, 'horn_web': 1.0, 'horn_pcd': 14.0,
    'pinion_z0': 54.3, 'pinion_t': 6.5, 'horn_recess': 2.6,
    'pod_x': (-23.0, 33.0), 'pod_y': (-15.5, 13.0),    # 舵机舱外形（舵机坐标系）
    'hold_down': (22.0, 29.5, -7.0, 9.0),               # 顶板下的压柱（舵机坐标系 x0, x1, y0, y1），压住舵机顶面
}
TAN = math.tan(math.radians(P['wedge']))
BOLT_AZ = (0.0, 120.0, 240.0)
P['ring_z1'] = P['ring_z0'] + P['ring_t']
P['gear_rp'] = P['gear_m'] * P['gear_Nr'] / 2
P['pin_rp'] = P['gear_m'] * P['gear_Np'] / 2
P['servo_r'] = P['gear_rp'] + P['pin_rp']          # 舵机轴到中心 = 齿轮中心距 66
# 舵机高度链：小齿轮底面 → 舵盘顶面（= 小齿轮凹槽底）→ 花键顶（顶在舵盘中心隔板下）→ 机壳顶 → 机壳底（坐在舵机舱底上）
HORN_TOP = P['pinion_z0'] + P['horn_recess']
SPLINE_END = HORN_TOP - P['horn_web']
CASE_TOP = SPLINE_END - P['servo_spline']
CASE_BOT = CASE_TOP - P['servo_h']
HORN_BOT = HORN_TOP - P['horn_t'] - P['horn_hub_h']
REAR_END = CASE_BOT - P['servo_boss_h'] - P['servo_rear']   # 后轴下端
GROMMET_Z = CASE_BOT + P['grommet'][3]                       # 出线护套中心高度
GAP_Y = -(P['servo_w'] / 2 + P['servo_clr']) - P['cable_gap']  # 走线缝内壁（舵机坐标系 y）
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
    """舵机舱外形：舵机 + 出线弯折区 + 走线缝 + 小齿轮外加壁厚，和壳体外壁取凸包，圆滑并入壳体"""
    o, _, _ = servo_frame()
    (x0, x1), (y0, y1) = P['pod_x'], P['pod_y']
    pts = [servo_xy(x, yy) for x in (x0, x1) for yy in (y0, y1)]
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
    if flare > 0:   # 喇叭口缺口：顶部照防转键的 45° 尖顶往外让 grow，打印时缺口顶不用搭桥
        zr = P['key_h'] - 3 + grow * (math.sqrt(2) - 1)
        rt = 1 + grow * (math.sqrt(2) - 1)
        sec = [(-hw - flare, -1), (hw + flare, -1), (hw + flare, 0), (hw, flare), (hw, zr), (rt, h), (-rt, h), (-hw, zr),
               (-hw, flare), (-hw - flare, 0)]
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


def channel_section():
    """锁舌滑槽截面（切向 y × 高度 z）：竖壁 + 45° 斜顶 + 窄平顶。喇叭口朝下打印时滑槽顶不用支撑。"""
    zc = P['bolt_z0'] - 0.3
    cw = P['bolt_w'] / 2 + P['clr']
    zf, yf = P['roof_flat'], P['roof_y']
    zw = zf - (cw - yf)
    return [(-cw, zc), (cw, zc), (cw, zw), (yf, zf), (-yf, zf), (-cw, zw)]


def housing():
    """壳体：导向喇叭 + 喉部 + 3 条锁舌滑槽 + 拨销槽 + 凸轮环轴颈 + 围挡 + 舵机舱 + 螺柱。喇叭口朝下打印，45° 内壁、滑槽斜顶都不用支撑。"""
    m, rim, b, R, Rf = P['mouth_r'], P['rim_r'], P['bore_r'], P['body_r'], P['flange_r']
    zc = P['bolt_z0'] - 0.3          # 滑槽底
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
    sec = channel_section()
    for az in BOLT_AZ:
        r_in, r_out = b - 1, 50.0
        ch = cq.Workplane('YZ').workplane(offset=r_in).polyline(sec).close().extrude(r_out - r_in)
        h = h.cut(rot_z(ch, az))
        r_lo = P['nose_ext'] + P['pin_s'] - P['pin_d'] / 2 - 0.4
        r_hi = P['nose_ret'] + P['pin_s'] + P['pin_d'] / 2 + 0.4
        z_s = P['roof_flat'] - 0.1
        # 拨销槽和滑槽平顶一样宽（4.5）：槽边正好落在 45° 斜顶上，没有悬空的窄边
        slot = cq.Workplane('XY').workplane(offset=z_s).center((r_lo + r_hi) / 2, 0).rect(r_hi - r_lo, 2 * P['roof_y']).extrude(zt - z_s + 0.2)
        h = h.cut(rot_z(slot, az))
        seat = cq.Workplane('YZ').workplane(offset=r_out - 1).polyline(teardrop(0, zc + 0.3 + P['bolt_h'] / 2, P['spring_d'] / 2)).close().extrude(2.0)
        h = h.cut(rot_z(seat, az))
    # 舵机舱（RDS3218 没有安装耳）：舵机坐在舱底，下端 Ø13 凸台插进定位孔（定位输出轴），四周留 0.3 间隙防转，
    # 顶板下的压柱压住机壳顶面；输出轴一端留 10.5 mm 给出线护套和弯线，线沿舵机内侧的缝走到小齿轮外面再竖直往上
    a, L, w, c = P['servo_axis_off'], P['servo_len'], P['servo_w'], P['servo_clr']
    top = P['top_z0'] + 1
    o, _, _ = servo_frame()
    h = h.cut(servo_box(-a - c, L - a + c, -w / 2 - c, w / 2 + c, CASE_BOT, top))                   # 机身
    h = h.cut(cyl(o[0], o[1], P['servo_boss_d'] / 2 + 0.2, CASE_BOT - P['servo_boss_h'] - 0.3, CASE_BOT + 0.1))  # 下凸台定位孔 Ø13.4
    h = h.cut(cyl(o[0], o[1], P['servo_rear_d'] / 2 + 0.5, REAR_END - 0.5, CASE_BOT))              # 后轴让位 Ø7
    gw, gh = P['grommet'][:2]
    zf = GROMMET_Z - gh / 2 - P['cable_floor']
    h = h.cut(servo_box(-a - P['cable_bay'], -a + 0.1, GAP_Y, gw / 2 + 0.6, zf, top))               # 出线弯折区
    h = h.cut(servo_box(-a - 0.1, P['cable_rise'][1] + 0.5, GAP_Y, -w / 2 - c + 0.1, zf, top))    # 内侧走线缝
    h = h.cut(cyl(o[0], o[1], P['pin_rp'] + P['gear_m'] + 1.5, P['pinion_z0'] - 1.3, top))          # 小齿轮让位
    # 喇叭口下沿的防转键缺口（带 45° 导入，顶部 45° 尖顶）
    for az in P['key_az']:
        h = h.cut(key_solid(az, grow=0.4, flare=4.0, r_in=P['key_r'][0] - 0.8, r_out=rim + 2, h=P['key_h'] + 0.4))
    return h


def teardrop(cx, cy, r, n=36):
    """水滴形孔截面（尖朝 +y）：横放打印的孔顶是 45° 尖顶，不会塌。返回点列。"""
    pts = [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in
           (math.radians(135 + 270 * i / n) for i in range(n + 1))]     # 从 135° 顺着绕到 45°（不含顶部 90° 扇形）
    return pts + [(cx, cy + r * math.sqrt(2))]


def bolt():
    """锁舌（局部坐标：x = 离鼻尖的径向距离，z = 离底面高度，宽度方向居中）。
    鼻端下方 45° 倒角（被顶开），鼻端顶部是与蘑菇头下表面相同的 15° 内凹锥面（面接触），竖直拨销孔，尾部弹簧孔。
    侧放打印（+y 朝上）：拨销孔、弹簧孔都是横孔，做成尖朝 +y 的水滴形；上面两条长边 45° 倒角，配壳体滑槽的 45° 斜顶。"""
    L, H, w = P['bolt_len'], P['bolt_h'], P['bolt_w']
    prof = [(P['bevel'], 0), (L, 0), (L, H), (0, H), (0, P['bevel'])]
    b = cq.Workplane('XZ').polyline(prof).close().extrude(w / 2, both=True)
    big = 90.0
    cone = revolve([(0, Z_H0), (big, Z_H0 + big * TAN), (big, Z_H0 + big * TAN + 40), (0, Z_H0 + big * TAN + 40)])
    b = b.cut(cone.translate((-P['nose_seat'], 0, -P['bolt_z0'])))
    # 顶边倒角：与滑槽 45° 斜顶保持 clr 的法向间隙
    k = P['roof_flat'] + P['roof_y'] - P['clr'] * math.sqrt(2) - P['bolt_z0']   # 倒角面 z = k − |y|
    for s in (1, -1):
        tri = [(s * (k - H - 1), H + 1), (s * (w / 2 + 1), H + 1), (s * (w / 2 + 1), k - (w / 2 + 1))]
        b = b.cut(cq.Workplane('YZ').workplane(offset=-1).polyline(tri).close().extrude(L + 2))
    # 拨销孔：Ø3.2 水滴形盲孔，从顶面往下 9 mm，底留 1 mm（销压到底就是正确高度）
    b = b.cut(prism(teardrop(P['pin_s'], 0, P['pin_hole_d'] / 2), H - P['pin_hole_depth'], H + 1))
    # 弹簧孔：Ø7 水滴形，从尾端往里 10 mm
    sp = [(q, p + H / 2) for p, q in teardrop(0, 0, P['spring_d'] / 2)]   # YZ 工作面坐标 (y, z)，尖朝 +y
    b = b.cut(cq.Workplane('YZ').workplane(offset=L - P['spring_depth']).polyline(sp).close().extrude(P['spring_depth'] + 1))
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
    """舵机小齿轮（24 齿）：底面 Ø20.5 凹槽套住 Ø20 金属圆盘舵盘，4 颗 M3 螺丝从上面穿过 Ø3.5 孔拧进舵盘的螺纹孔（Ø14 圆上）。
    中心 Ø7 孔让开舵盘中心那颗固定螺丝的头。"""
    wp = prism(gear_outline(P['gear_m'], P['gear_Np']), 0, P['pinion_t'])
    wp = wp.cut(cyl(0, 0, P['horn_d'] / 2 + 0.25, -1, P['horn_recess']))
    wp = wp.cut(cyl(0, 0, 3.5, -1, P['pinion_t'] + 1))
    for k in range(4):
        x, y = polar(P['horn_pcd'] / 2, 90 * k)
        wp = wp.cut(cyl(x, y, 1.75, -1, P['pinion_t'] + 1))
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
    o, _, _ = servo_frame()
    tp = tp.cut(cyl(o[0], o[1], 10.5, z0 - 1, z0 + 3.4))                 # 小齿轮上 4 颗 M3 螺丝头的让位（随小齿轮转动）
    x0, x1 = P['cable_rise']
    hl, hw = P['cable_hole']
    xc, yc = x0 + 3.5, GAP_Y + 0.6                                           # 孔中心：竖直走线段内侧
    tp = tp.cut(servo_box(xc - hl / 2, xc + hl / 2, yc - hw / 2, yc + hw / 2, z0 - 1, z0 + t + 1))   # 走线孔 11×6：插头能穿过
    hx0, hx1, hy0, hy1 = P['hold_down']
    tp = tp.union(servo_box(hx0, hx1, hy0, hy1, CASE_TOP + 0.5, z0 + 0.5))   # 压柱：底面离舵机顶 0.5，贴 1 mm 泡棉压紧
    return tp


# ———————————— 预览用的非打印件 ————————————
SERVO_BAND = (9.8, 27.6)   # RDS3218 红色铝合金中壳的上下界（离机壳底），上下是黑色塑料盖（按厂家 STEP）


def dummy_servo():
    """RDS3218 黑色部分：上下盖、两端凸台、输出花键、后轴、出线护套"""
    a, L, w = P['servo_axis_off'], P['servo_len'], P['servo_w']
    o, _, _ = servo_frame()
    s = servo_box(-a, L - a, -w / 2, w / 2, CASE_BOT, CASE_BOT + SERVO_BAND[0])
    s = s.union(servo_box(-a, L - a, -w / 2, w / 2, CASE_BOT + SERVO_BAND[1], CASE_TOP))
    br = P['servo_boss_d'] / 2
    s = s.union(cyl(o[0], o[1], br, CASE_TOP, CASE_TOP + P['servo_boss_h']))
    s = s.union(cyl(o[0], o[1], 3.0, CASE_TOP, SPLINE_END))
    s = s.union(cyl(o[0], o[1], br, CASE_BOT - P['servo_boss_h'], CASE_BOT))
    s = s.union(cyl(o[0], o[1], P['servo_rear_d'] / 2, REAR_END, CASE_BOT))
    gw, gh, gl, _ = P['grommet']
    s = s.union(servo_box(-a - gl, -a, -gw / 2, gw / 2, GROMMET_Z - gh / 2, GROMMET_Z + gh / 2))
    return s


def dummy_servo_case():
    a, L, w = P['servo_axis_off'], P['servo_len'], P['servo_w']
    return servo_box(-a, L - a, -w / 2, w / 2, CASE_BOT + SERVO_BAND[0], CASE_BOT + SERVO_BAND[1])


def dummy_horn():
    o, _, _ = servo_frame()
    h = cyl(o[0], o[1], P['horn_hub_d'] / 2, HORN_BOT, HORN_TOP - P['horn_t'])
    h = h.union(cyl(o[0], o[1], P['horn_d'] / 2, HORN_TOP - P['horn_t'], HORN_TOP))
    h = h.cut(cyl(o[0], o[1], 3.0, HORN_BOT - 1, SPLINE_END))                 # 花键孔（套在输出花键上）
    return h.cut(cyl(o[0], o[1], 1.6, SPLINE_END - 0.01, HORN_TOP + 1))       # 中心隔板上的螺丝孔


def dummy_cable():
    """舵机线示意（三芯扁线 4×1.4）：出护套 → 在弯折区拐向内侧 → 沿内侧缝走到小齿轮外面 → 竖直往上穿出顶板"""
    a, cw, ct = P['servo_axis_off'], P['cable_w'], P['cable_t']
    gl = P['grommet'][2]
    yc = GAP_Y + P['cable_gap'] / 2                  # 走线缝中线
    xb = -a - P['cable_bend'] + ct / 2 + 0.3         # 弯折区里竖着走的那一段（离端面 ≈ 8 mm）
    x0, x1 = P['cable_rise']
    zg = GROMMET_Z
    c = servo_box(xb - ct / 2, -a - gl, -cw / 2, cw / 2, zg - ct / 2, zg + ct / 2)                 # 出护套，扁平朝前
    c = c.union(servo_box(xb - ct / 2, xb + ct / 2, yc - ct / 2, cw / 2, zg - cw / 2, zg + cw / 2))   # 拐弯，沿端面走向内侧
    c = c.union(servo_box(xb - ct / 2, x1, yc - ct / 2, yc + ct / 2, zg - cw / 2, zg + cw / 2))      # 沿内侧缝
    c = c.union(servo_box(x0, x1, yc - ct / 2, yc + ct / 2, zg - cw / 2, P['top_z0'] + P['top_t'] + 6))  # 竖直往上出顶板
    return c


def dummy_m6():
    top = P['peg_top']
    b = cyl(0, 0, 5.0, top - 6.0, top)
    b = b.union(cyl(0, 0, 6.0, top - 7.6, top - 6.0))
    b = b.union(cyl(0, 0, 3.0, top - 7.6 - 65.0, top - 7.6))
    b = b.union(cq.Workplane('XY').workplane(offset=-6.5).polygon(6, 10.0 / math.cos(math.pi / 6)).extrude(5.0))
    return b


def dummy_pin():
    """M3×18 圆头圆柱销：平头（带倒角）朝下压到孔底，半球圆头朝上插进凸轮环"""
    r, L, d = P['pin_d'] / 2, P['pin_len'], P['pin_dome']
    p = cyl(0, 0, r, 0, L - d)
    return p.union(cq.Workplane('XY').sphere(r).translate((0, 0, L - d)).intersect(cyl(0, 0, r, L - d, L)))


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
    for k in ('servo', 'servo_case', 'horn', 'cable'):
        out[k] = parts['_' + k]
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
        '_servo': dummy_servo(), '_servo_case': dummy_servo_case(), '_horn': dummy_horn(), '_cable': dummy_cable(),
        '_m6': dummy_m6(), '_pin': dummy_pin(),
    }


PRINT = {  # 打印件：数量、建议打印朝向、建议材料
    'housing': (1, '喇叭口朝下贴床；45° 内壁、法兰下 45° 斜面、锁舌滑槽 45° 斜顶都不用支撑', 'PETG'),
    'top_plate': (1, '上表面朝下贴床', 'PETG'),
    'cam_ring': (1, '平放', 'PETG'),
    'pinion': (1, '平放，舵盘凹槽朝上', 'PETG / PA'),
    'latch_bolt': (3, '侧放（12 mm 宽度方向竖直），层纹平行于受力面；销孔、弹簧孔是水滴形，不用支撑', 'PETG / PA-CF'),
    'passive_base': (1, '底面贴床，立柱朝上', 'PETG'),
    'passive_head': (1, '倒放：顶面贴床', 'PETG / PA-CF'),
}
COLORS = {'housing': (0.92, 0.91, 0.89), 'top_plate': (0.92, 0.91, 0.89), 'cam_ring': (0.95, 0.42, 0.12),
          'pinion': (0.95, 0.42, 0.12), 'latch_bolt': (0.16, 0.16, 0.18), 'passive_base': (0.92, 0.91, 0.89),
          'passive_head': (0.16, 0.16, 0.18), 'pin': (0.7, 0.72, 0.75), 'spring': (0.7, 0.72, 0.75),
          'servo_case': (0.78, 0.12, 0.10), 'servo': (0.1, 0.1, 0.12), 'horn': (0.80, 0.81, 0.83),
          'cable': (0.55, 0.36, 0.18), 'm6': (0.7, 0.72, 0.75)}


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
    info = dict(params=P, z=dict(tip=Z_TIP, neck=Z_NECK, head_edge=Z_HEAD_EDGE, case_top=CASE_TOP, case_bot=CASE_BOT, horn_top=HORN_TOP),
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
    print(f'Z_TIP={Z_TIP:.2f} Z_NECK={Z_NECK:.2f} Z_HEAD_EDGE={Z_HEAD_EDGE:.2f} CASE_TOP={CASE_TOP:.2f} CASE_BOT={CASE_BOT:.2f} HORN_TOP={HORN_TOP:.2f}')
