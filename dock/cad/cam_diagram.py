# UDI-1 凸轮环原理图：左边是凸轮环俯视（环坐标系）和三个工位下拨销在槽里的位置，
# 右边是锁舌鼻尖半径允许范围随凸轮环转角的变化。
# 用法：python cam_diagram.py [输出路径]   （默认 ../img/07_凸轮环原理.png）
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import PathPatch, FancyArrowPatch
from matplotlib.path import Path
from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient
import udi1

P = udi1.P
FONT = '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'
if os.path.exists(FONT):
    font_manager.fontManager.addfont(FONT)
    plt.rcParams['font.family'] = font_manager.FontProperties(fname=FONT).get_name()
plt.rcParams['axes.unicode_minus'] = False

INK, INK2, GRID, AXIS = '#191919', '#666666', '#e7e7e7', '#c2c2c2'
STATE = [  # 名称、凸轮环转角、鼻尖半径、颜色（分类色 1–3，配文字标注）
    ('锁定', P['th_lock'], P['nose_seat'], '#257de0'),
    ('就绪', P['th_ready'], P['nose_ext'], '#f47230'),
    ('打开', P['th_open'], P['nose_ret'], '#00b894'),
]
servo = lambda th: (th - P['th_lock']) * P['gear_Nr'] / P['gear_Np']


def patch(geom, **kw):
    verts, codes = [], []
    for poly in getattr(geom, 'geoms', [geom]):
        poly = orient(poly, 1.0)
        for ring in [poly.exterior] + list(poly.interiors):
            c = list(ring.coords)
            verts += c
            codes += [Path.MOVETO] + [Path.LINETO] * (len(c) - 2) + [Path.CLOSEPOLY]
    return PathPatch(Path(verts, codes), **kw)


def ring_2d():
    g = udi1.gear_outline(P['gear_m'], P['gear_Nr'])
    a0, a1 = P['sector']
    wedge = Polygon([(0, 0)] + [udi1.polar(80, a0 + (a1 - a0) * i / 40) for i in range(41)])
    teeth = g.intersection(wedge).difference(Point(0, 0).buffer(P['ring_ro'] - 1.0, quad_segs=64))
    ring = Point(0, 0).buffer(P['ring_ro'], quad_segs=96).union(teeth).difference(Point(0, 0).buffer(P['ring_ri'], quad_segs=96))
    for az in udi1.BOLT_AZ:
        ring = ring.difference(udi1.cam_slot_region(az))
    return ring


def left(ax):
    ax.set_aspect('equal')
    ax.axis('off')
    ax.add_patch(patch(ring_2d(), facecolor='#f3f1ee', edgecolor=INK2, lw=1.0))
    # 拨销在三个工位的位置（环坐标系：方位 = 拨销方位 − 环转角）
    for az in udi1.BOLT_AZ:
        for name, th, nose, col in STATE:
            x, y = udi1.polar(nose + P['pin_s'], az - th)
            ax.add_patch(plt.Circle((x, y), P['pin_d'] / 2, facecolor=col, edgecolor='white', lw=1.6, zorder=3))
    # 只给 0° 那条槽写标注，标注放在环外右侧
    spots = {'锁定': (60, 9), '就绪': (60, -6), '打开': (60, -24)}
    for name, th, nose, col in STATE:
        x, y = udi1.polar(nose + P['pin_s'], -th)
        ax.annotate(f'{name}  θ={th:g}°', (x, y), spots[name], fontsize=12, color=INK, ha='left', va='center',
                    arrowprops=dict(arrowstyle='-', color=INK2, lw=0.8, shrinkA=3, shrinkB=5))
    ax.text(0, 0, '凸轮环\n内孔套在\n壳体轴颈上', ha='center', va='center', fontsize=10.5, color=INK2, linespacing=1.5)
    a0, a1 = P['sector']
    mx, my = udi1.polar(P['ring_ro'] + 9, (a0 + a1) / 2)
    ax.text(mx + 2, my + 4, '扇形齿 m1.5\n（舵机小齿轮 z24 驱动）', fontsize=10.5, color=INK2, ha='left', va='center')
    # 转向箭头：环逆时针转 = 由锁定转向打开
    arc = FancyArrowPatch(udi1.polar(55, -100), udi1.polar(55, -62), connectionstyle='arc3,rad=0.2',
                          arrowstyle='-|>', mutation_scale=16, color=INK2, lw=1.2)
    ax.add_patch(arc)
    tx, ty = udi1.polar(62, -84)
    ax.text(tx, ty - 2, '环逆时针转\n锁定 → 就绪 → 打开', fontsize=10.5, color=INK2, ha='left', va='top', linespacing=1.4)
    ax.set_xlim(-60, 92)
    ax.set_ylim(-68, 64)
    ax.set_title('凸轮环俯视（随环转动的坐标系）\n圆点 = 三个工位时拨销在槽里的位置；拨销半径越大，锁舌缩得越深',
                 fontsize=12, color=INK2, loc='left', pad=6, linespacing=1.5)


def right(ax):
    ths = [-1 + 0.1 * i for i in range(481)]
    lo = [udi1.cam_bounds(t)[0] - P['pin_s'] for t in ths]
    hi = [udi1.cam_bounds(t)[1] - P['pin_s'] for t in ths]
    ax.fill_between(ths, lo, hi, color='#e9e6e1', lw=0, zorder=1)
    ax.plot(ths, lo, color=INK2, lw=1.4, zorder=2)
    ax.plot(ths, hi, color=INK2, lw=1.4, zorder=2)
    # 参考线（标注放在图框外右侧）
    refs = [(P['nose_seat'], '13 锁定位置'), (P['head_r'], '18 蘑菇头半径'), (P['bore_r'], '19 喉部半径')]
    for y, txt in refs:
        ax.axhline(y, color='#8a8a8a', lw=0.9, ls=(0, (4, 3)), zorder=1.5)
        ax.text(47.4, y, txt, fontsize=10.5, color=INK2, ha='left', va='center', clip_on=False)
    # 工位
    for name, th, nose, col in STATE:
        ax.axvline(th, ymin=(11.0 - 10) / 13, color=col, lw=1.6, zorder=2.5)   # 从 11 起画，不压底部区段标注
        ax.plot([th], [nose], 'o', ms=10, color=col, mec='white', mew=2, zorder=4)
    tags = [(P['th_lock'], f'锁定 θ={P["th_lock"]:g}°', '舵机 0°\n上限 14 < 18：蘑菇头拉不出来\n同心圆弧：锁舌受拉推不动环', 'left'),
            (P['th_ready'], f'就绪 θ={P["th_ready"]:g}°', f'舵机 {servo(P["th_ready"]):.0f}°\n弹簧把锁舌推到 11.5\n可被顶回 → 自动捕获', 'left'),
            (P['th_open'], f'打开 θ={P["th_open"]:g}°', f'舵机 {servo(P["th_open"]):.0f}°\n下限 19.5 > 19\n锁舌全缩回 → 释放', 'right')]
    for x, head, body, ha in tags:
        x += 0.6 if ha == 'left' else -0.6
        ax.text(x, 22.85, head, fontsize=11.5, color=INK, ha=ha, va='top')
        ax.text(x, 22.15, body, fontsize=10, color=INK2, ha=ha, va='top', linespacing=1.5)
    # 区段
    c1, c2, c3, c4, c5 = P['cam']
    segs = [(-1, c1, '停留'), (c1, c2, '斜坡'), (c2, c3, '就绪段'), (c3, c4, '斜坡'), (c4, 47, '打开')]
    for a, b, txt in segs:
        ax.annotate('', (a + 0.25, 10.35), (b - 0.25, 10.35), arrowprops=dict(arrowstyle='|-|', color=AXIS, lw=1.0,
                                                                               mutation_scale=3))
        ax.text((a + b) / 2, 10.55, txt, fontsize=10, color=INK2, ha='center', va='bottom')
    ax.set_xlim(-1, 47)
    ax.set_ylim(10, 23)
    ax.set_yticks([10, 12, 14, 16, 18, 20])
    ax.set_xlabel('凸轮环转角 θ（°）', fontsize=11, color=INK2)
    ax.set_ylabel('锁舌鼻尖半径允许范围（mm）', fontsize=11, color=INK2)
    ax.grid(axis='y', color=GRID, lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=10)
    ax.set_title('锁舌行程随凸轮环转角的变化（灰带 = 允许范围）', fontsize=12, color=INK2, loc='left', pad=6)


def main(out):
    fig = plt.figure(figsize=(16, 8.2), dpi=150, facecolor='white')
    fig.text(0.035, 0.955, 'UDI-1 凸轮环：一个转角，三个工位', fontsize=19, color=INK, ha='left', va='top', weight='bold')
    fig.text(0.035, 0.905, '舵机经 24:64 齿轮转动凸轮环，环上三条槽带动三个锁舌上的拨销：'
             '就绪时锁舌只受弹簧，可被顶回（软捕获）；锁定时被槽限位（硬锁）；打开时被强制收回（释放）',
             fontsize=11.5, color=INK2, ha='left', va='top')
    left(fig.add_axes([0.02, 0.04, 0.43, 0.78]))
    right(fig.add_axes([0.505, 0.10, 0.40, 0.72]))
    fig.savefig(out, facecolor='white')
    print('已写出', out)


if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, '..', 'img', '07_凸轮环原理.png'))
