# UDI-1 强度与扭矩粗算：用来判断方向、选舵机和弹簧，最终以拉力和振动试验为准。
# 用法：python calc.py          （需要与 udi1.py 同目录）
# 所有假设都在 A 里，改了重跑即可。单位：N、mm、MPa（N/mm²）、N·mm。
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import udi1

P = udi1.P
G = 9.81
A = dict(
    m=10.0,          # 六足机器人 + 探测设备总质量（kg）——假设值，待用户确认
    n_dyn=3.0,       # 动载系数：机动、阵风、起吊冲击
    sf=2.0,          # 打印件安全系数
    uneven=1.5,      # 三个锁舌受力不均系数
    h_cg=120.0,      # 载荷重心在接口平面以下的距离（mm）——假设值
    a_lat=1.0,       # 横向加速度（g），偏载工况
    r_pivot=56.0,    # 偏载时翻转支点：定心锥唇与喇叭内壁的接触半径
    k_spring=0.6,    # 锁舌弹簧刚度（N/mm），OD6 × 线径 0.6 × 自由长 25，约 12 圈有效
    L_free=25.0,     # 弹簧自由长（mm）
    eta=0.9,         # 齿轮效率
    mu=(0.1, 0.3),   # 摩擦系数：涂 PTFE 润滑脂 / 干摩擦 PETG
    tau_key=10.0,    # 防转键根部层间剪切许用应力（MPa），竖直打印，按层间算
)
T15 = math.tan(math.radians(P['wedge']))
S15, C15 = math.sin(math.radians(P['wedge'])), math.cos(math.radians(P['wedge']))
kgcm = lambda nmm: nmm / G / 10.0      # N·mm → kg·cm
rows = []


def out(name, value, note=''):
    rows.append((name, value, note))
    print(f'  {name:30s} {value:>14s}  {note}')


def wedge_push(V, mu):
    """锁舌顶面 15° 楔面受竖直载荷 V 时，把锁舌往外推的径向力（负值 = 自锁，要往外拉才能退）。
    含楔面摩擦和锁舌底面（槽底）摩擦，锁舌往外退的方向。"""
    N = V / (C15 + mu * S15)
    return N * (S15 - mu * C15 - mu * (C15 + mu * S15))


def spring(nose):
    return A['k_spring'] * (A['L_free'] - (31.0 - nose))   # 弹簧长度 = 31 − 鼻尖半径（见 udi1.placed）


def cam_factor(alpha, mu):
    """斜坡推拨销：环切向力 / 拨销径向阻力。含斜坡摩擦和锁舌在槽里的侧向摩擦。"""
    t = math.tan(alpha + math.atan(mu))
    return t / (1 - mu * t)


def main():
    m, n, sf, un = A['m'], A['n_dyn'], A['sf'], A['uneven']
    W = m * G
    F = W * n * sf
    V = F / 3 * un
    print('== 1 设计载荷 ==')
    out('静重', f'{W:.0f} N', f'{m:g} kg')
    out('设计载荷', f'{F:.0f} N', f'× 动载 {n:g} × 安全系数 {sf:g}')
    out('单个锁舌（不均 ×1.5）', f'{V:.0f} N', '下面按这个值校核锁舌、拨销')

    print('== 2 锁舌（PETG，侧放打印） ==')
    head_r, seat, bore = P['head_r'], P['nose_seat'], P['bore_r']
    c_len = head_r - seat                       # 楔面径向接触长度
    lever = bore - (seat + head_r) / 2          # 接触中心到喉部壁的悬臂
    b, h = P['bolt_w'], P['bolt_h']
    k = P['roof_flat'] + P['roof_y'] - P['clr'] * math.sqrt(2) - P['bolt_z0']     # 锁舌顶边 45° 倒角面：z = k − |y|（锁舌局部坐标）
    z_cone = lambda r: udi1.Z_TIP + (r - seat) * T15 - P['bolt_z0']               # 半径 r 处楔面高度
    ws = [min(b, 2 * (k - z_cone(seat + c_len * i / 50))) for i in range(51)]
    b_eff = sum(ws) / len(ws)
    out('楔面接触', f'{c_len:g} × {b_eff:.1f} mm', f'鼻尖 {seat:g} ~ 蘑菇头边缘 {head_r:g}；宽度是扣掉顶边倒角后的平均值（{min(ws):.1f}~{max(ws):.1f}）')
    out('悬臂弯曲应力', f'{V * lever / (b * h * h / 6):.1f} MPa', f'悬臂 {lever:g} mm，截面 {b:g}×{h:g}')
    out('剪应力', f'{1.5 * V / (b * h):.1f} MPa', '')
    out('楔面挤压', f'{V / C15 / (c_len * b_eff):.1f} MPa', 'PETG 层内强度约 40–50 MPa，层间约 20–30 MPa')

    print('== 3 拨销与凸轮环（锁定工位） ==')
    pin_bot = P['bolt_z0'] + P['bolt_h'] - P['pin_hole_depth']            # 销压到盲孔底
    eng_top = min(P['ring_z1'], pin_bot + P['pin_len'] - P['pin_dome'])    # 圆头以下的圆柱段才和凸轮槽壁接触
    Lr = eng_top - P['ring_z0']
    a_pin = (P['ring_z0'] + eng_top) / 2 - (P['bolt_z0'] + P['bolt_h'])    # 槽壁合力作用点到锁舌顶面
    d, Ls = P['pin_d'], P['pin_hole_depth']
    for mu in (0.0,) + A['mu']:
        Fr = max(0.0, wedge_push(V, mu))
        tag = f'μ={mu:g}' + ('（无摩擦，最坏）' if mu == 0 else '')
        out(f'楔面外推力 {tag}', f'{Fr:.0f} N', '由凸轮环锁定段（同心圆弧）挡住' if Fr > 0 else '楔面自锁，不外推')
        if mu == 0.0:
            out('拨销弯曲应力（304 Ø3）', f'{Fr * a_pin / (math.pi * d ** 3 / 32):.0f} MPa', f'力臂 {a_pin:.2f} mm；304 不锈钢屈服 ≥ 205 MPa（退火态下限）')
            out('销孔边缘挤压（PETG）', f'{Fr / (d * Ls) * (4 + 6 * a_pin / Ls):.0f} MPa', f'盲孔深 {Ls:g} mm；全机最高的塑料应力，拉力试验重点看这里')
            out('凸轮槽壁挤压', f'{Fr / (d * Lr):.1f} MPa', f'圆头以下与环接触 {Lr:.1f} mm')
    out('楔角 vs 摩擦角', f'tan15° = {T15:.3f}', 'μ 低于此值时载荷会把锁舌往外推，所以必须有凸轮锁定段')

    print('== 4 蘑菇头与 M6 螺栓 ==')
    t_head = P['peg_top'] - udi1.Z_NECK
    out('蘑菇头 r10 圆柱面剪应力', f'{F / (2 * math.pi * P["neck_r"] * t_head):.2f} MPa', f'厚 {t_head:.1f} mm')
    out('M6 8.8 级保证载荷', f'{20.1 * 600 / 1000:.1f} kN', f'约为设计载荷的 {20.1 * 600 / F:.0f} 倍')
    for T in (1.0, 1.2):
        Fp = T * 1000 / (0.2 * 6)
        out(f'拧紧 {T:g} N·m 预紧力', f'{Fp:.0f} N', f'垫圈下 {Fp / (math.pi / 4 * (12 ** 2 - 6.4 ** 2)):.0f} MPa，螺母下 {Fp / (0.866 * 100 - math.pi / 4 * 6.4 ** 2):.0f} MPa')

    print('== 5 偏载：1 g 竖直 + 横向加速度，重心在接口下方 ==')
    M = W * A['a_lat'] * A['h_cg']
    rb = (seat + head_r) / 2
    ds = [A['r_pivot'] + rb * math.cos(math.radians(p)) for p in udi1.BOLT_AZ]
    Fm = M * max(ds) / sum(x * x for x in ds)
    out('翻转力矩', f'{M / 1000:.1f} N·m', f'{A["a_lat"]:g} g × 重心 {A["h_cg"]:g} mm')
    out('最受力锁舌', f'{Fm + W / 3:.0f} N', f'力矩 {Fm:.0f} + 自重 {W / 3:.0f}；×{sf:g} 后 {(Fm + W / 3) * sf:.0f} N，小于工况 1 的 {V:.0f} N')
    kA = P['key_w'] * (P['key_r'][1] - P['key_r'][0])
    rk = sum(P['key_r']) / 2
    out('防转键可承受偏航扭矩', f'{2 * kA * A["tau_key"] * rk / 1000:.0f} N·m', f'两个键，根部 {kA:g} mm²，层间许用 {A["tau_key"]:g} MPa')

    print('== 6 弹簧与捕获力 ==')
    for nose, what in ((P['nose_ext'], '就绪（伸出）'), (seat, '锁定'), (head_r, '让过蘑菇头'), (P['nose_ret'], '完全缩回')):
        out(f'弹簧力 @ 鼻尖 {nose:g}（{what}）', f'{spring(nose):.1f} N', f'弹簧长 {31 - nose:g} mm')
    out('锁定预紧（弹簧经楔面上拉）', f'{3 * spring(seat) / T15:.0f} N', '无摩擦理论值；有摩擦时更小，载荷超过它后会有 ≤0.27 mm 竖向间隙')
    for mu in A['mu']:
        f45 = cam_factor(math.radians(45), mu)
        out(f'捕获力 μ={mu:g}', f'{3 * spring(head_r) * f45:.0f} N', '蘑菇头 45° 导入锥顶开三个锁舌（峰值）')

    print('== 7 舵机扭矩 ==')
    r_pin = P['pin_s'] + (P['nose_ext'] + P['nose_ret']) / 2
    c1, c2, c3, c4, c5 = P['cam']
    alpha = math.atan((P['nose_ret'] - P['nose_ext']) / (r_pin * math.radians(c4 - c3)))
    ratio = P['gear_Np'] / P['gear_Nr']
    out('打开斜坡压力角', f'{math.degrees(alpha):.1f}°', f'{c3:g}°→{c4:g}° 拨销外移 {P["nose_ret"] - P["nose_ext"]:g} mm，r≈{r_pin:g}')
    out('舵机转角范围', f'{(P["th_open"] - P["th_lock"]) / ratio:.0f}°', '锁定 → 打开')
    for mu in A['mu']:
        f = cam_factor(alpha, mu)
        Fs = spring(P['nose_ret'])
        T0 = 3 * Fs * f * r_pin * ratio / A['eta']
        Fl = max(0.0, Fs - wedge_push(W / 3, mu))     # 带 1 g 载荷解锁：楔面自锁时要额外往外拉
        T1 = 3 * Fl * f * r_pin * ratio / A['eta']
        out(f'空载解锁 μ={mu:g}', f'{kgcm(T0):.1f} kg·cm', f'斜坡系数 {f:.2f}')
        out(f'吊着 {m:g} kg 解锁 μ={mu:g}', f'{kgcm(T1):.1f} kg·cm', '正常流程应先让六足机器人站稳卸载再解锁')

    print('== 8 紧固件 ==')
    out('顶板 ← 壳体 5×M3 热熔螺母', f'{F / 5:.0f} N/个', '热熔螺母拔出力约 700–1000 N')
    out('无人机 ← 顶板 4×M4 热熔螺母', f'{F / 4:.0f} N/个', '')
    out('六足机器人 ← 底板 4×M4', f'{F / 4:.0f} N/个', '')
    return rows


if __name__ == '__main__':
    main()
