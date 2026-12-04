# UDI-1 打印排版：把全部打印件（7 种 9 件，锁舌 ×3）合成一个打印文件
#
# 读入 udi1.py 导出的 stl/*.stl（已经是打印朝向、底面在 z = 0），在打印平台上自动排版
# （只绕竖直轴转动和平移，不改打印朝向），导出：
#   stl/udi1_all_parts.3mf   多对象 3MF：每件一个对象（锁舌1–3 各一个），名称含中英文和建议填充率；
#                            附 PrusaSlicer 的分零件设置（填充率、填充图案、外壁 5 圈、顶底各 6 层）
#   stl/udi1_all_parts.stl   同样排版的单个 STL，给不读 3MF 的软件用（导入后用“拆分为对象”分开）
#   img/08_打印排版.png       排版图
# 默认把 9 件排进尽量小的正方形（零件间距 8 mm），放在 300 × 300 mm 平台的中央。
#
# 用法：python plate.py                  默认排版（上面三个文件）
#       python plate.py --bed 256x256    按自己的打印平台排：一盘放不下就分几盘，每盘一个 3MF 和 STL，
#                                        文件名带平台尺寸和盘号（例如 stl/udi1_all_parts_256x256_1.3mf），不出排版图
#       python plate.py --gap 6          改零件间距（mm）
#       python plate.py --out 目录        输出到别的目录（不出排版图），试排时用
import argparse, io, itertools, logging, math, os, sys, zipfile
from xml.sax.saxutils import escape, quoteattr
import numpy as np
import trimesh
from shapely import affinity, contains_xy
from shapely.geometry import Polygon, box
from shapely.ops import polylabel, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import udi1

ROOT = os.path.join(HERE, '..')
DEFAULT_BED = (300.0, 300.0)
NAMES = {'housing': '壳体', 'top_plate': '顶板', 'cam_ring': '凸轮环', 'pinion': '小齿轮',
         'latch_bolt': '锁舌', 'passive_base': '被动端底板', 'passive_head': '蘑菇头'}
INFILL = {'housing': 40, 'top_plate': 40, 'passive_base': 40}   # 其余小零件 100%
COMMON = {'perimeters': '5', 'top_solid_layers': '6', 'bottom_solid_layers': '6'}   # 第 7 节通用设置
ROUND = {'pinion', 'passive_head'}   # 近似圆形，排版时不必转
GROUPS = [('无人机端', {'housing', 'top_plate', 'cam_ring', 'pinion', 'latch_bolt'}),
          ('六足机器人端', {'passive_base', 'passive_head'})]


def infill(key):
    return INFILL.get(key, 100)


def obj_name(key, idx=None):
    return f'{NAMES[key]}{idx or ""} {key} 填充{infill(key)}%'


def named(placed):
    """按第 7 节的零件顺序排好，每件配上对象名称；同种多件编号（锁舌1、锁舌2、锁舌3）"""
    order = sorted(placed, key=lambda p: list(udi1.PRINT).index(p['key']))
    total = {k: sum(p['key'] == k for p in placed) for k in udi1.PRINT}
    seen = {k: 0 for k in udi1.PRINT}
    out = []
    for p in order:
        seen[p['key']] += 1
        out.append((p, obj_name(p['key'], seen[p['key']] if total[p['key']] > 1 else None)))
    return out


def slicer_cfg(key):
    """PrusaSlicer 分零件设置；100% 时 gyroid 不可用，改直线填充"""
    f = infill(key)
    return dict(COMMON, fill_density=f'{f}%', fill_pattern='gyroid' if f < 100 else 'rectilinear')


# ———————————— 排版 ————————————
RES = 1.0   # 栅格 1 mm


def projection(mesh):
    """零件在平台上的投影（整个高度都算），含内孔"""
    tri = mesh.vertices[mesh.faces][:, :, :2]
    d, e = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    keep = np.abs(d[:, 0] * e[:, 1] - d[:, 1] * e[:, 0]) > 1e-9
    return unary_union([Polygon(t) for t in tri[keep]]).buffer(0)


def outline(proj):
    """排版用的外轮廓：不利用内孔，略放大 0.05 mm 抵消简化误差"""
    geoms = proj.geoms if proj.geom_type == 'MultiPolygon' else [proj]
    return unary_union([Polygon(g.exterior) for g in geoms]).buffer(0.05, quad_segs=4).simplify(0.05)


def posed(geom, p):
    return affinity.translate(affinity.rotate(geom, p['ang'], origin=(0, 0)), p['tx'], p['ty'])


def raster(poly, grow, x0, y0, nx, ny):
    """保守栅格化：格子与 poly.buffer(grow) 有交集就标记（格子中心到多边形的距离不超过半条对角线）"""
    g = poly.buffer(grow + RES * 0.7072, quad_segs=8)
    X, Y = np.meshgrid(x0 + (np.arange(nx) + 0.5) * RES, y0 + (np.arange(ny) + 0.5) * RES)
    return contains_xy(g, X, Y).astype(np.float32)


class Packer:
    """栅格 + FFT 相关运算找所有不重叠的位置，按启发式挑一个。两个栅格都是保守的，
    相关值为 0 就保证真实间距 ≥ gap；最后再用精确几何复核。"""

    def __init__(self, sil, gap):
        self.sil, self.gap, self.kc = sil, gap, {}
        self.angles = {k: [0] if k in ROUND else list(range(0, 360, 45 if k == 'latch_bolt' else 15)) for k in sil}

    def kernel(self, key, ang):
        if (key, ang) not in self.kc:
            q = affinity.rotate(self.sil[key], ang, origin=(0, 0))
            x0, y0, x1, y1 = q.bounds
            kx0, ky0 = math.floor((x0 - 1) / RES) * RES, math.floor((y0 - 1) / RES) * RES
            nx, ny = math.ceil((x1 + 1 - kx0) / RES), math.ceil((y1 + 1 - ky0) / RES)
            self.kc[(key, ang)] = (raster(q, 0, kx0, ky0, nx, ny), kx0, ky0, q)
        return self.kc[(key, ang)]

    def empty(self, W, H):
        return dict(O=np.zeros((int(round(H / RES)), int(round(W / RES))), np.float32), placed=[])

    def place(self, plate, key, heur):
        """在这一盘上放 key；放得下就更新 plate 并返回 True"""
        O = plate['O']
        Hn, Wn = O.shape
        FO = np.fft.rfft2(O)
        top0 = max([p['top'] for p in plate['placed']], default=0)
        right0 = max([p['right'] for p in plate['placed']], default=0)
        best = None
        for ang in self.angles[key]:
            K, kx0, ky0, q = self.kernel(key, ang)
            h, w = K.shape
            if h > Hn or w > Wn:
                continue
            Kp = np.zeros_like(O)
            Kp[:h, :w] = K
            c = np.fft.irfft2(FO * np.conj(np.fft.rfft2(Kp)), s=O.shape)[:Hn - h + 1, :Wn - w + 1]
            ii, jj = np.nonzero(c < 0.5)
            if not len(ii):
                continue
            if heur == 'BL':      # 先靠下，再靠左
                sc = ii * 4.0 * Wn + jj
            elif heur == 'LB':    # 先靠左，再靠下
                sc = jj * 4.0 * Hn + ii
            else:                 # 已占区域的外包正方形最小
                side = np.maximum(np.maximum(ii + h, top0), np.maximum(jj + w, right0))
                sc = side * 16.0 * Hn * Wn + (ii + jj) * 2.0 * Wn + ii
            a = int(np.argmin(sc))
            if best is None or sc[a] < best[0]:
                best = (sc[a], ang, int(ii[a]), int(jj[a]), h, w)
        if best is None:
            return False
        _, ang, i, j, h, w = best
        K, kx0, ky0, q = self.kernel(key, ang)
        tx, ty = j * RES - kx0, i * RES - ky0
        poly = affinity.translate(q, tx, ty)
        plate['placed'].append(dict(key=key, ang=ang, tx=tx, ty=ty, poly=poly, top=i + h, right=j + w))
        plate['O'] = np.maximum(O, raster(poly, self.gap, 0, 0, Wn, Hn))
        return True

    def single(self, order, S, heur):
        plate = self.empty(S, S)
        for key in order:
            if not self.place(plate, key, heur):
                return None
        return plate['placed']

    def compact(self, items, S_max):
        """一盘：从 S_max 往下找能放下全部零件的最小正方形"""
        big = sorted(['housing', 'top_plate', 'passive_base'])
        rest = [k for k in items if k not in big and k != 'cam_ring']
        best = None
        S = int(S_max)
        while S > 0:
            found = None
            for perm in itertools.permutations(big):
                for at in (3, 2):
                    order = list(perm)
                    order.insert(at, 'cam_ring')
                    order += rest
                    for heur in ('BL', 'LB', 'SQ'):
                        pl = self.single(order, S, heur)
                        if pl and verify(pl, S, S, self.gap) is None:
                            found = pl
                            break
                    if found:
                        break
                if found:
                    break
            if not found:
                break
            best = (S, found)
            S -= 2
        return best

    def plates(self, items, W, H):
        """多盘：先试无人机端、六足机器人端分开排，盘数不比混排多就用分开排的结果"""
        mixed = self.greedy(items, W, H)
        split = [pl for _, grp in GROUPS for pl in self.greedy([k for k in items if k in grp], W, H)]
        return split if len(split) <= len(mixed) else mixed

    def greedy(self, items, W, H):
        """按面积从大到小，放进第一个放得下的盘，都放不下就开新盘"""
        order = sorted(items, key=lambda k: -self.sil[k].area)
        plates = []
        for key in order:
            for pl in plates:
                if self.place(pl, key, 'BL'):
                    break
            else:
                pl = self.empty(W, H)
                if not self.place(pl, key, 'BL'):
                    raise SystemExit(f'{key} 比平台 {W:g} × {H:g} mm 还大，放不下')
                plates.append(pl)
        return [p['placed'] for p in plates]


def verify(placed, W, H, gap):
    """精确复核：都在平台内、两两间距 ≥ gap。没问题返回 None"""
    bed = box(0, 0, W, H)
    for p in placed:
        if not bed.buffer(1e-6).contains(p['poly']):
            return f'{p["key"]} 超出平台'
    for a, b in itertools.combinations(placed, 2):
        d = a['poly'].distance(b['poly'])
        if d < gap - 1e-6:
            return f'{a["key"]} 与 {b["key"]} 间距 {d:.2f} mm'
    return None


def center(placed, W, H):
    """把一盘零件整体挪到平台中央，返回占地尺寸"""
    x0, y0, x1, y1 = unary_union([p['poly'] for p in placed]).bounds
    dx, dy = round((W - (x1 - x0)) / 2 - x0, 3), round((H - (y1 - y0)) / 2 - y0, 3)
    for p in placed:
        p['tx'] += dx
        p['ty'] += dy
        p['poly'] = affinity.translate(p['poly'], dx, dy)
    return x1 - x0, y1 - y0


# ———————————— 导出 ————————————
def matrix(p):
    c, s = math.cos(math.radians(p['ang'])), math.sin(math.radians(p['ang']))
    return c, s, p['tx'], p['ty']


def placed_mesh(mesh, p):
    c, s, tx, ty = matrix(p)
    m = mesh.copy()
    m.apply_transform(np.array([[c, -s, 0, tx], [s, c, 0, ty], [0, 0, 1, 0], [0, 0, 0, 1]]))
    return m


def write_stl(path, meshes, header):
    tris = np.concatenate([m.vertices[m.faces] for m in meshes]).astype(np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    rec = np.zeros(len(tris), dtype=[('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')])
    rec['n'], rec['v'] = n, tris
    with open(path, 'wb') as f:
        f.write(header.encode('ascii')[:80].ljust(80, b' '))
        f.write(np.uint32(len(tris)).tobytes())
        f.write(rec.tobytes())


def num(x):
    s = f'{round(x, 9) + 0.0:.9f}'.rstrip('0').rstrip('.')
    return '0' if s in ('', '-0') else s


def zput(z, name, data):
    zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))   # 固定时间戳：内容不变，文件字节就不变
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = 0o644 << 16
    z.writestr(zi, data)


def write_3mf(path, meshes, placed, title, thumb_png):
    """3MF 核心规范：每件一个 object（网格在零件自身坐标）和一个 build item（绕 z 转 + 平移）。
    3 个锁舌也各是一个对象，不用“一个对象多个实例”：PrusaSlicer 读别的软件生成的 3MF 时会把多实例拆成
    几个对象，拆出来的不带分零件设置。另附 Metadata/Slic3r_PE_model.config：PrusaSlicer 读取对象名称和分零件设置。"""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<model unit="millimeter" xml:lang="zh-CN" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
           f' <metadata name="Title">{escape(title)}</metadata>',
           ' <metadata name="Application">UDI-1 dock/cad/plate.py</metadata>',
           ' <resources>']
    cfg = ['<?xml version="1.0" encoding="UTF-8"?>', '<config>']
    build = []
    for oid, (p, name) in enumerate(named(placed), 1):
        k = p['key']
        m = meshes[k]
        v = np.round(m.vertices, 4) + 0.0
        out.append(f'  <object id="{oid}" name={quoteattr(name)} type="model">')
        out.append('   <mesh>')
        out.append('    <vertices>')
        out.extend(f'     <vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in v)
        out.append('    </vertices>')
        out.append('    <triangles>')
        out.extend(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
        out.append('    </triangles>')
        out.append('   </mesh>')
        out.append('  </object>')
        cfg.append(f' <object id="{oid}" instances_count="1">')
        cfg.append(f'  <metadata type="object" key="name" value={quoteattr(name)}/>')
        for key, val in sorted(slicer_cfg(k).items()):
            cfg.append(f'  <metadata type="object" key="{key}" value="{val}"/>')
        cfg.append(f'  <volume firstid="0" lastid="{len(m.faces) - 1}">')
        cfg.append(f'   <metadata type="volume" key="name" value={quoteattr(name)}/>')
        cfg.append('   <metadata type="volume" key="volume_type" value="ModelPart"/>')
        cfg.append('   <metadata type="volume" key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>')
        cfg.append('  </volume>')
        cfg.append(' </object>')
        c, s, tx, ty = matrix(p)
        t = [c, s, 0, -s, c, 0, 0, 0, 1, tx, ty, 0]   # 3MF 行向量约定：[x y z 1] · M
        build.append(f'  <item objectid="{oid}" transform="{" ".join(num(x) for x in t)}"/>')
    out.append(' </resources>')
    out.append(' <build>')
    out.extend(build)
    out.append(' </build>')
    out.append('</model>')
    cfg.append('</config>')
    ctypes = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
              ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
              ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
              ' <Default Extension="png" ContentType="image/png"/>\n'
              ' <Default Extension="config" ContentType="text/xml"/>\n'
              '</Types>\n')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
            ' <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
            ' <Relationship Target="/Metadata/thumbnail.png" Id="rel1" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>\n'
            '</Relationships>\n')
    with zipfile.ZipFile(path, 'w') as z:
        zput(z, '[Content_Types].xml', ctypes)
        zput(z, '_rels/.rels', rels)
        zput(z, '3D/3dmodel.model', '\n'.join(out) + '\n')
        zput(z, 'Metadata/Slic3r_PE_model.config', '\n'.join(cfg) + '\n')
        zput(z, 'Metadata/thumbnail.png', thumb_png)


# ———————————— 排版图 ————————————
def fill_color(key):
    return '#%02x%02x%02x' % tuple(int(round(c * 255)) for c in udi1.COLORS[key])


def geom_patch(g, **kw):
    """带孔多边形 → matplotlib 补片"""
    from matplotlib.path import Path
    from matplotlib.patches import PathPatch
    verts, codes = [], []
    for poly in (g.geoms if g.geom_type == 'MultiPolygon' else [g]):
        for ring in [poly.exterior, *poly.interiors]:
            c = np.asarray(ring.coords)
            verts += c.tolist()
            codes += [Path.MOVETO] + [Path.LINETO] * (len(c) - 2) + [Path.CLOSEPOLY]
    return PathPatch(Path(verts, codes), **kw)


def draw_plate(ax, placed, W, H, proj, labels=True):
    from matplotlib.patches import FancyBboxPatch
    ax.add_patch(FancyBboxPatch((0, 0), W, H, boxstyle='round,pad=0,rounding_size=6', fc='#eceef1', ec='#b5b9bf', lw=1.0))
    for p in placed:
        g = p['poly']
        col = fill_color(p['key'])
        dark = p['key'] in ('latch_bolt', 'passive_head', 'cam_ring', 'pinion')
        ax.add_patch(geom_patch(posed(proj[p['key']], p), fc=col, ec='#3a3d42' if not dark else '#1b1c1f', lw=0.8))
        if not labels:
            continue
        k = p['key']
        chip = dict(boxstyle='round,pad=0.3', fc='white', ec='#9a9da3', lw=0.6, alpha=0.93)
        if g.area > 5000:   # 大件：标签放在离边缘和孔最远的地方
            full = posed(proj[k], p)
            body = max(full.geoms, key=lambda q: q.area) if full.geom_type == 'MultiPolygon' else full
            pt = polylabel(body, tolerance=0.5)
            ax.text(pt.x, pt.y, f'{NAMES[k]}\n填充 {infill(k)}%', ha='center', va='center', fontsize=12,
                    color='#24262a', linespacing=1.4, bbox=chip)
        else:
            c = g.centroid
            ax.text(c.x, c.y, NAMES[k], ha='center', va='center', fontsize=8 if k == 'latch_bolt' else 9.5, color='#24262a',
                    rotation=(p['ang'] + 90) % 180 - 90 if k == 'latch_bolt' else 0,
                    bbox=dict(chip, boxstyle='round,pad=0.15' if k == 'latch_bolt' else 'round,pad=0.25'))
    ax.set_xlim(-4, W + 4)
    ax.set_ylim(-4, H + 4)
    ax.set_aspect('equal')
    ax.axis('off')


def thumbnail(placed, W, H, proj):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(4, 4), dpi=128, facecolor='white')
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.96])
    draw_plate(ax, placed, W, H, proj, labels=False)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', facecolor='white', metadata={'Software': None})
    plt.close(fig)
    return buf.getvalue()


def figure(path, placed, W, H, size, gap, proj):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.patches import Rectangle
    logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)   # 文泉驿正黑没有粗体，不必提示
    font = '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'
    if os.path.exists(font):
        font_manager.fontManager.addfont(font)
        plt.rcParams['font.family'] = font_manager.FontProperties(fname=font).get_name()
    INK, INK2 = '#191919', '#666666'
    fig = plt.figure(figsize=(16, 9), dpi=150, facecolor='white')
    fig.text(0.035, 0.95, 'UDI-1 打印排版：全部 9 件排在一盘', fontsize=19, color=INK, ha='left', va='top', weight='bold')
    fig.text(0.035, 0.902, 'stl/udi1_all_parts.3mf（同样排版的单个 STL：stl/udi1_all_parts.stl）。'
             '零件已按第 7 节的打印朝向摆好，排版时只绕竖直轴转动，不用再旋转。', fontsize=11.5, color=INK2, ha='left', va='top')
    ax = fig.add_axes([0.03, 0.04, 0.50, 0.80])
    draw_plate(ax, placed, W, H, proj)
    x0, y0, x1, y1 = unary_union([p['poly'] for p in placed]).bounds
    ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False, ec='#8a8f96', lw=0.9, ls=(0, (4, 3))))
    ax.text((x0 + x1) / 2, y1 + 1.5, f'占地 {size[0]:.0f} × {size[1]:.0f} mm', ha='center', va='bottom', fontsize=10, color=INK2)
    ax.text(W / 2, -2, f'平台 {W:.0f} × {H:.0f} mm（前）', ha='center', va='top', fontsize=10, color=INK2)
    # 右侧说明
    tx = 0.57
    y = 0.80
    fig.text(tx, y, '填充（已写进 3MF，PrusaSlicer 打开即生效）', fontsize=13, color=INK, ha='left', va='top', weight='bold')
    groups = [('housing', '壳体、顶板、被动端底板：填充 40% gyroid'),
              ('cam_ring', '凸轮环、小齿轮：填充 100%'),
              ('latch_bolt', '锁舌 ×3、蘑菇头：填充 100%')]
    for i, (k, t) in enumerate(groups):
        yy = y - 0.06 - i * 0.05
        fig.add_artist(Rectangle((tx, yy - 0.012), 0.018, 0.026, transform=fig.transFigure, fc=fill_color(k),
                                 ec='#3a3d42', lw=0.8))
        fig.text(tx + 0.027, yy, t, fontsize=12, color=INK, ha='left', va='center')
    notes = [
        f'零件间距 ≥ {gap:g} mm，全部 9 件占地 {size[0]:.0f} × {size[1]:.0f} mm，',
        f'需要 ≥ {W:.0f} × {H:.0f} mm 的打印平台。',
        '',
        '平台小一些（例如 256 × 256）：运行',
        'python plate.py --bed 256x256 按你的平台重排，',
        '放不下一盘就分几盘，每盘一个文件。',
        '',
        '其他切片软件（Bambu Studio、OrcaSlicer、Cura）：',
        '对象名称里写了填充率，请给 100% 的零件单独设置。',
        '',
        '通用设置：PETG，喷嘴 0.4 mm，层高 0.2 mm，',
        '外壁 5 圈，顶底各 6 层，不用支撑。',
    ]
    fig.text(tx, y - 0.25, '\n'.join(notes), fontsize=12, color=INK2, ha='left', va='top', linespacing=1.75)
    fig.savefig(path, facecolor='white', metadata={'Software': None})
    plt.close(fig)


# ———————————— 主程序 ————————————
def main():
    ap = argparse.ArgumentParser(description='把 UDI-1 全部打印件合成一个打印文件')
    ap.add_argument('--bed', help='打印平台尺寸，例如 256x256；不给就按 300x300 排成一盘并出排版图')
    ap.add_argument('--gap', type=float, default=8.0, help='零件间距 mm（默认 8）')
    ap.add_argument('--out', help='输出目录（默认 dock/stl；给了就不出排版图）')
    a = ap.parse_args()
    W, H = (float(x) for x in a.bed.lower().split('x')) if a.bed else DEFAULT_BED
    stl_dir = os.path.join(ROOT, 'stl')
    out_dir = a.out or stl_dir
    os.makedirs(out_dir, exist_ok=True)
    meshes = {k: trimesh.load(os.path.join(stl_dir, f'{k}.stl')) for k in udi1.PRINT}
    for k, m in meshes.items():
        assert m.is_watertight and m.is_winding_consistent and m.volume > 0, f'{k}.stl 网格有问题'
        assert abs(m.bounds[0][2]) < 1e-6, f'{k}.stl 没有落在 z = 0'
    items = [k for k, (qty, _, _) in udi1.PRINT.items() for _ in range(qty)]
    proj = {k: projection(m) for k, m in meshes.items()}
    pk = Packer({k: outline(g) for k, g in proj.items()}, a.gap)

    one = pk.compact(items, min(W, H))
    if one:
        plates = [one[1]]
    else:
        plates = pk.plates(items, W, H)
    tag = '' if not a.bed else f'_{W:g}x{H:g}'
    for n, placed in enumerate(plates, 1):
        size = center(placed, W, H)
        err = verify(placed, W, H, a.gap)
        if err:
            raise SystemExit('排版复核失败：' + err)
        gmin = f"{min(x['poly'].distance(y['poly']) for x, y in itertools.combinations(placed, 2)):.2f} mm" if len(placed) > 1 else '—'
        base = 'udi1_all_parts' + tag + (f'_{n}' if len(plates) > 1 else '')
        pieces = [placed_mesh(meshes[p['key']], p) for p in placed]
        z = np.array([[m.bounds[0][2], m.bounds[1][2]] for m in pieces])
        side = [g for g, ks in GROUPS if all(p['key'] in ks for p in placed)]
        title = f'UDI-1 通用对接接口 打印件 {len(placed)} 件' + (f'（第 {n}/{len(plates)} 盘' + (f'，{side[0]}' if side else '') + '）' if len(plates) > 1 else '')
        write_3mf(os.path.join(out_dir, base + '.3mf'), meshes, placed, title, thumbnail(placed, W, H, proj))
        write_stl(os.path.join(out_dir, base + '.stl'), pieces,
                  f'UDI-1 print parts, {len(placed)} pcs, layout {size[0]:.0f}x{size[1]:.0f} mm on {W:g}x{H:g} bed')
        print(f'第 {n}/{len(plates)} 盘' + (f'（{side[0]}）' if side and len(plates) > 1 else '') + f'：{len(placed)} 件，占地 {size[0]:.1f} × {size[1]:.1f} mm（平台 {W:g} × {H:g}），'
              f'最小间距 {gmin}，高 {z[:, 1].max():.1f} mm，最低点 z = {round(z[:, 0].min(), 3) + 0.0:.3f}')
        for p, name in named(placed):
            print(f'  {name:24s} 转 {p["ang"]:3d}°  中心 ({p["tx"]:6.1f}, {p["ty"]:6.1f})')
        print('  写出', os.path.relpath(os.path.join(out_dir, base + '.3mf'), ROOT), '和 .stl')
        if not a.bed and not a.out:
            img = os.path.join(ROOT, 'img', '08_打印排版.png')
            figure(img, placed, W, H, size, a.gap, proj)
            print('  写出', os.path.relpath(img, ROOT))


if __name__ == '__main__':
    main()
