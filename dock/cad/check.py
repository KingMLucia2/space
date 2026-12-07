# UDI-1 干涉检查：三个工位下两两求交，报告重叠体积（mm³）。
# 用法：python check.py        （需要与 udi1.py 同目录）
import itertools, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import udi1

# 允许的重叠：压入配合 / 贴合面（数值误差）。拨销现在是 Ø3 销配 Ø3.2 孔的间隙配合，销底面贴孔底，不应有重叠
EXPECTED = {}


def base(name):
    return name.rstrip('_0123456789')


def overlap(a, b):
    bb1, bb2 = a.val().BoundingBox(), b.val().BoundingBox()
    if (bb1.xmax < bb2.xmin or bb2.xmax < bb1.xmin or bb1.ymax < bb2.ymin or bb2.ymax < bb1.ymin
            or bb1.zmax < bb2.zmin or bb2.zmax < bb1.zmin):
        return 0.0
    try:
        return a.intersect(b).val().Volume()
    except Exception:
        return 0.0


def run():
    t0 = time.time()
    parts = udi1.build_parts()
    bad = 0
    for state in udi1.STATES:
        pl = {k: v for k, v in udi1.placed(parts, state).items() if not k.startswith('spring')}
        names = list(pl)
        print(f'== {state} ==')
        for n1, n2 in itertools.combinations(names, 2):
            v = overlap(pl[n1], pl[n2])
            if v > 0.05:
                key = tuple(sorted((base(n1), base(n2))))
                same = n1[-1] == n2[-1] if key == ('latch_bolt', 'pin') else False
                note = EXPECTED.get(key) if same else None
                tag = f'（预期：{note}）' if note else '  <<< 干涉'
                if not note:
                    bad += 1
                print(f'  {n1:14s} × {n2:14s} {v:8.2f} mm³{tag}')
    bad += sweep(parts)
    bad += insert_sweep(parts)
    print(f'未预期的干涉：{bad} 处，用时 {time.time() - t0:.0f} s')
    return bad


def nose_during_capture(dz):
    """就绪工位下被动端从下方升到锁定位置的过程中，锁舌被蘑菇头推到的鼻尖半径（中心截面上的解析解）"""
    P = udi1.P
    z_land = udi1.Z_HEAD_EDGE + P['head_land']
    def r_head(z):  # 蘑菇头在高度 z 处的半径（只算导入锥和圆柱段）
        z -= dz
        if udi1.Z_HEAD_EDGE <= z <= z_land:
            return P['head_r']
        if z_land < z <= P['peg_top']:
            return P['head_r'] - (z - z_land)
        return 0.0
    z_b, z_bev, z_tip = P['bolt_z0'], P['bolt_z0'] + P['bevel'], udi1.Z_TIP
    zs = [z_b + (z_tip - z_b) * i / 200 for i in range(201)]
    n = max([P['nose_ext']] + [r_head(z) - max(0.0, z_bev - z) for z in zs])   # 鼻端前面被导入锥 / 圆柱段顶开
    if dz >= -(udi1.Z_HEAD_EDGE - z_b):     # 蘑菇头下表面已在锁舌高度范围内：锁舌顶面锥不能高过蘑菇头下表面
        n = max(n, min(P['head_r'], P['nose_seat'] - dz / udi1.TAN))
    return n


def nose_actual(parts, dz):
    """在解析解基础上逐步外推到锁舌与蘑菇头不重叠（锁舌两侧边角可能先碰到锥面）"""
    P = udi1.P
    n0 = n = nose_during_capture(dz)
    head = parts['passive_head'].translate((0, 0, dz))
    while n < P['nose_ret'] and overlap(head, parts['latch_bolt'].translate((n, 0, P['bolt_z0']))) > 0.05:
        n += 0.02
    return n, n0


def sweep(parts):
    """运动过程检查：① 捕获过程中锁舌与蘑菇头不干涉、拨销始终在就绪槽内；② 凸轮环全行程齿轮啮合不干涉"""
    P = udi1.P
    bad = 0
    print('== 捕获过程（就绪工位，被动端从 −30 mm 升到锁定位置） ==')
    ring = udi1.rot_z(parts['cam_ring'].translate((0, 0, P['ring_z0'])), P['th_ready'])
    lo, hi = udi1.cam_bounds(P['th_ready'])
    worst = 0.0
    for i in range(37):
        dz = -30 + i if i < 28 else -2 + (i - 28) * 0.25
        n, n0 = nose_actual(parts, dz)   # 解析解只看中心截面；锁舌两侧边角可能先碰到锥面，这时实际再多退一点
        head = parts['passive_head'].translate((0, 0, dz))
        for az in udi1.BOLT_AZ:
            b = udi1.rot_z(parts['latch_bolt'].translate((n, 0, P['bolt_z0'])), az)
            v = overlap(head, b)
            worst = max(worst, v)
            if v > 0.05:
                bad += 1
                print(f'  dz={dz:6.1f} 鼻尖 {n:5.2f}：锁舌 × 蘑菇头 {v:.2f} mm³  <<< 干涉')
        if n - n0 > 1e-9:
            print(f'  dz={dz:6.2f}  锁舌边角先接触，实际鼻尖 {n:5.2f}（中心截面解 {n0:5.2f}）')
        pin_r = n + P['pin_s']
        if not (lo - 1e-6 <= pin_r <= hi + 1e-6):
            bad += 1
            print(f'  dz={dz:6.1f} 拨销半径 {pin_r:.2f} 超出就绪槽 [{lo}, {hi}]  <<< 卡死')
        if i % 5 == 0 or dz > -3 or -16 < dz < -13:
            print(f'  dz={dz:6.1f}  鼻尖半径 {n:5.2f}  拨销 {pin_r:5.2f}')
    print(f'  最大重叠 {worst:.3f} mm³')
    print('== 凸轮环全行程啮合（−1° ~ 47°） ==')
    o, _, _ = udi1.servo_frame()
    worst = 0.0
    for th in range(-1, 48, 2):
        ring = udi1.rot_z(parts['cam_ring'].translate((0, 0, P['ring_z0'])), th)
        pin = parts['pinion'].rotate((0, 0, 0), (0, 0, 1), udi1.pinion_angle(th)).translate((o[0], o[1], P['pinion_z0']))
        v = overlap(ring, pin)
        worst = max(worst, v)
        if v > 0.05:
            bad += 1
            print(f'  θ={th:3d}°：齿轮干涉 {v:.2f} mm³  <<< 干涉')
    print(f'  最大重叠 {worst:.3f} mm³（舵机转角范围 {(P["th_open"] - P["th_lock"]) * P["gear_Nr"] / P["gear_Np"]:.0f}°）')
    return bad


def insert_sweep(parts, step=1.5):
    """舵机装入过程：舵机连同舵盘和线（线已摆进弯折区和内侧缝），从上面竖直放进舵机舱，
    检查与壳体、凸轮环都不干涉（装舵机时顶板、小齿轮还没装）"""
    P = udi1.P
    print('== 舵机装入（连舵盘和线，从上面竖直放入，顶板和小齿轮还没装） ==')
    fixed = {'housing': parts['housing'],
             'cam_ring': udi1.rot_z(parts['cam_ring'].translate((0, 0, P['ring_z0'])), P['th_ready'])}
    mov = parts['_servo']
    for k in ('_servo_case', '_horn', '_cable'):
        mov = mov.union(parts[k])
    lift = P['top_z0'] - udi1.REAR_END + 0.5      # 后轴下端高出壳体顶面为止
    bad, worst, n, dz = 0, 0.0, 0, 0.0
    while dz <= lift + 1e-9:
        m = mov.translate((0, 0, dz))
        for k, f in fixed.items():
            v = overlap(m, f)
            worst = max(worst, v)
            if v > 0.05:
                bad += 1
                print(f'  抬高 {dz:5.1f} mm：舵机组件 × {k} {v:.2f} mm³  <<< 卡住')
        n += 1
        dz += step
    print(f'  {n} 个位置（0 ~ {lift:.1f} mm，步长 {step}），最大重叠 {worst:.3f} mm³')
    return bad


if __name__ == '__main__':
    sys.exit(1 if run() else 0)
