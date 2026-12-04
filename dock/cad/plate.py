# UDI-1 打印排版：把全部打印件（7 种 9 件，锁舌 ×3）合成打印文件
#
# 读入 udi1.py 导出的 stl/*.stl（已经是打印朝向、底面在 z = 0），在打印平台上自动排版
# （只绕竖直轴转动和平移，不改打印朝向），导出：
#   stl/udi1_all_parts.3mf   9 件排在一盘：尽量小的正方形（零件间距 8 mm），放在 300 × 300 mm 平台中央。
#                            每件一个对象（锁舌1–3 各一个），名称含中英文和建议填充率；
#                            附 PrusaSlicer 的分零件设置（填充率、填充图案、外壁 5 圈、顶底各 6 层）
#   stl/udi1_all_parts.stl   同样排版的单个 STL，给不读 3MF 的软件用（导入后用“拆分为对象”分开）
#   img/08_打印排版.png       这一盘的排版图
#   stl/udi1_x1c_1.3mf、stl/udi1_x1c_2.3mf
#                            拓竹 X1C（平台 256 × 256）分两盘：避开左前角禁放区和前沿冲刷线带，整盘居中；
#                            按填充率分盘，在拓竹工作室里要单独设置的零件最少（见 PRINTERS）
#   img/09_X1C打印排版.png    这两盘的排版图和拓竹工作室的设置
#
# 用法：python plate.py                  生成上面全部文件
#       python plate.py --printer x1c    只生成拓竹 X1C 的两盘
#       python plate.py --bed 256x256    按任意平台排：一盘放不下就分几盘，每盘一个 3MF 和 STL，
#                                        文件名带平台尺寸和盘号（例如 stl/udi1_all_parts_256x256_1.3mf），不出排版图；
#                                        不考虑禁放区和冲刷线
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
BIG_AREA = 5000.0   # 投影面积 mm² 超过这个算大件（壳体、顶板、凸轮环、被动端底板），其余是小零件
GROUPS = [('无人机端', {'housing', 'top_plate', 'cam_ring', 'pinion', 'latch_bolt'}),
          ('六足机器人端', {'passive_base', 'passive_head'})]
# 已知打印机。拓竹工作室读别的软件生成的 3MF 时只读几何数据，不读分零件设置，导入时还可能把整盘重新居中。
# 所以每盘都居中排，并按填充率分盘：每盘用一个全局填充率，要单独设置的零件越少越好。
PRINTERS = {
    'x1c': dict(
        label='拓竹 X1C', file='udi1_x1c', fig='09_X1C打印排版.png',
        bed=(256.0, 256.0),
        exclude=[(0.0, 0.0, 18.0, 28.0)],   # 左前角禁放区：拓竹工作室 X1C 机型配置里的 bed_exclude_area
        front=13.0,   # 前沿冲刷线带：机型的起始 G-code 在 y ≤ 12 mm 画冲刷线和流量校准线
        edge=5.0,     # 有小零件的盘，左、右、后各留 5 mm：小零件（锁舌）单独加 Brim 也不会伸出平台
        # 第 1 盘两个大件，都是 40%，不用单独设置；第 2 盘其余 7 件（None），全局 100%，只有被动端底板改 40%。
        # 无人机端 7 件放不进一盘（去掉禁放区、冲刷线带和边距后可用 246 × 230），所以不按两端分盘。
        split=[['housing', 'top_plate'], None],
    ),
}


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


def plate_infill(placed):
    """一盘的全局填充率（让要单独设置的零件最少，一样多时取大的）和要单独设置的零件 [(名称, 填充率)]"""
    vals = [infill(p['key']) for p in placed]
    g = max(set(vals), key=lambda v: (vals.count(v), v))
    return g, [(name, infill(p['key'])) for p, name in named(placed) if infill(p['key']) != g]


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

    def empty(self, W, H, obstacles=()):
        O = np.zeros((int(round(H / RES)), int(round(W / RES))), np.float32)
        for ob in obstacles:   # 禁放区：零件离它和离别的零件一样，至少 gap
            O = np.maximum(O, raster(ob, self.gap, 0, 0, O.shape[1], O.shape[0]))
        return dict(O=O, placed=[])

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

    def fit(self, items, pr):
        """按打印机 pr 排一盘：平台前后各去掉冲刷线带宽度、左右各去掉边距，在中间这块里排（禁放区当障碍），
        整盘居中后再精确复核，取占地最小的。前后、左右各留得一样宽，居中后零件仍在冲刷线带和边距以内；
        切片软件导入时要是把整盘重新居中，位置也不会变。"""
        W, H = pr['bed']
        f = pr['front']
        e = pr['edge'] if any(self.sil[k].area <= BIG_AREA for k in items) else 0.0
        obst = [box(x0 - e, y0 - f, x1 - e, y1 - f) for x0, y0, x1, y1 in pr['exclude']]
        big = sorted({k for k in items if self.sil[k].area > BIG_AREA})
        rest = sorted((k for k in items if k not in big), key=lambda k: (-self.sil[k].area, k))
        best = None
        for perm in itertools.permutations(big):
            for heur in ('BL', 'LB', 'SQ'):
                pl = self.empty(W - 2 * e, H - 2 * f, obst)
                if not all(self.place(pl, k, heur) for k in [*perm, *rest]):
                    continue
                placed = [dict(p, tx=p['tx'] + e, ty=p['ty'] + f, poly=affinity.translate(p['poly'], e, f))
                          for p in pl['placed']]
                w, h = center(placed, W, H)
                if verify(placed, W, H, self.gap, pr) is None and (best is None or w * h < best[0] - 1e-6):
                    best = (w * h, placed)
        if best is None:
            raise SystemExit(f'{pr["label"]}：{"、".join(NAMES[k] for k in sorted(set(items)))} 排不进一盘')
        return best[1]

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


def verify(placed, W, H, gap, pr=None):
    """精确复核：都在平台内、两两间距 ≥ gap；给了打印机 pr，还要在前沿冲刷线带以外、离禁放区 ≥ gap，
    小零件离左右后边 ≥ 边距。没问题返回 None"""
    bed = box(0, 0, W, H)
    for p in placed:
        if not bed.buffer(1e-6).contains(p['poly']):
            return f'{p["key"]} 超出平台'
        if pr and p['poly'].bounds[1] < pr['front'] - 1e-6:
            return f'{p["key"]} 压到前沿冲刷线带'
        small = p['poly'].area <= BIG_AREA
        if pr and small and not box(pr['edge'], 0, W - pr['edge'], H - pr['edge']).buffer(1e-6).contains(p['poly']):
            return f'{p["key"]} 离平台边不到 {pr["edge"]:g} mm'
        for z in (pr['exclude'] if pr else []):
            if p['poly'].distance(box(*z)) < gap - 1e-6:
                return f'{p["key"]} 离禁放区不到 {gap:g} mm'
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


def draw_plate(ax, placed, W, H, proj, labels=True, pr=None):
    from matplotlib.patches import FancyBboxPatch, Rectangle
    ax.add_patch(FancyBboxPatch((0, 0), W, H, boxstyle='round,pad=0,rounding_size=6', fc='#eceef1', ec='#b5b9bf', lw=1.0))
    if pr:   # 前沿冲刷线带、禁放区
        f = pr['front']
        ax.add_patch(Rectangle((0, 0), W, f, fc='#e2e4e8', ec='#a9adb4', lw=0.6, hatch='////'))
        for x0, y0, x1, y1 in pr['exclude']:
            ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc='#f6d4d0', ec='#c8463b', lw=0.9, hatch='xxxx'))
        if labels:
            ax.text(W / 2, f / 2, f'冲刷线带（前沿 {f:g} mm）', ha='center', va='center', fontsize=8.5, color='#5b5f66',
                    bbox=dict(boxstyle='round,pad=0.15', fc='#eceef1', ec='none'))
            for x0, y0, x1, y1 in pr['exclude']:
                ax.annotate('禁放区', ((x0 + x1) / 2, y1), (x1 + 10, y1 + 12), fontsize=8.5, color='#c8463b', ha='left',
                            va='center', arrowprops=dict(arrowstyle='-', color='#c8463b', lw=0.7, shrinkA=1, shrinkB=1))
    for p in placed:
        g = p['poly']
        col = fill_color(p['key'])
        dark = p['key'] in ('latch_bolt', 'passive_head', 'cam_ring', 'pinion')
        ax.add_patch(geom_patch(posed(proj[p['key']], p), fc=col, ec='#3a3d42' if not dark else '#1b1c1f', lw=0.8))
        if not labels:
            continue
        k = p['key']
        chip = dict(boxstyle='round,pad=0.3', fc='white', ec='#9a9da3', lw=0.6, alpha=0.93)
        if g.area > BIG_AREA:   # 大件：标签放在离边缘和孔最远的地方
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


def thumbnail(placed, W, H, proj, pr=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(4, 4), dpi=128, facecolor='white')
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.96])
    draw_plate(ax, placed, W, H, proj, labels=False, pr=pr)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', facecolor='white', metadata={'Software': None})
    plt.close(fig)
    return buf.getvalue()


INK, INK2 = '#191919', '#666666'


def pyplot():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)   # 文泉驿正黑没有粗体，不必提示
    font = '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'
    if os.path.exists(font):
        font_manager.fontManager.addfont(font)
        plt.rcParams['font.family'] = font_manager.FontProperties(fname=font).get_name()
    return plt


def figure(path, placed, W, H, size, gap, proj):
    from matplotlib.patches import Rectangle
    plt = pyplot()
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
        '拓竹 X1C（256 × 256）：用分两盘的 stl/udi1_x1c_1.3mf、',
        'udi1_x1c_2.3mf 和拓竹工作室的设置（图 9）。',
        '别的平台：python plate.py --bed 宽x深 重排。',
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


def figure_printer(path, plates, pr, gap, proj):
    """已知打印机的几盘并排，右边写切片软件里的设置"""
    import collections
    plt = pyplot()
    W, H = pr['bed']
    n = len(plates)
    fig = plt.figure(figsize=(16, 9), dpi=150, facecolor='white')
    fig.text(0.035, 0.95, f'UDI-1 打印排版：{pr["label"]}，分 {n} 盘', fontsize=19, color=INK, ha='left', va='top',
             weight='bold')
    fig.text(0.035, 0.902, f'每盘一个文件，在拓竹工作室里各开一次。平台 {W:g} × {H:g} mm：零件避开左前角禁放区和前沿冲刷线带，'
             f'整盘居中，零件间距 ≥ {gap:g} mm。零件已按第 7 节的打印朝向摆好。', fontsize=11.5, color=INK2, ha='left', va='top')
    for i, placed in enumerate(plates):
        ax = fig.add_axes([0.02 + i * 0.345, 0.04, 0.335, 0.70])
        ax.set_anchor('N')   # 平台图贴着上面的说明
        draw_plate(ax, placed, W, H, proj, pr=pr)
        ax.text(W / 2, -2, f'平台 {W:g} × {H:g} mm（前）', ha='center', va='top', fontsize=10, color=INK2)
        cnt = collections.Counter(p['key'] for p in placed)
        parts = '、'.join(NAMES[k] + (f' ×{cnt[k]}' if cnt[k] > 1 else '') for k in udi1.PRINT if k in cnt)
        g, over = plate_infill(placed)
        rule = f'全局填充 {g}%' + ('（螺旋体）' if g < 100 else '') + (
            '；' + '、'.join(f'{nm.split()[0]}单独 {v}%' + ('（螺旋体）' if v < 100 else '') for nm, v in over)
            if over else '，不用单独设置')
        x = ax.get_position().x0 + 0.004
        fig.text(x, 0.835, f'第 {i + 1} 盘 · stl/{pr["file"]}_{i + 1}.3mf', fontsize=13, color=INK, ha='left', va='top',
                 weight='bold')
        fig.text(x, 0.800, parts, fontsize=11.5, color=INK, ha='left', va='top')
        fig.text(x, 0.770, rule, fontsize=11.5, color='#b4561f', ha='left', va='top')
    tx = 0.715
    fig.text(tx, 0.835, '拓竹工作室里这样设置', fontsize=13, color=INK, ha='left', va='top', weight='bold')
    steps = [
        ('1', '在电脑上用拓竹工作室打开 3MF（它是模型文件，\n打印机不能直接读）。提示“不是来自 Bambu Lab，\n只加载几何数据和颜色数据”，点确定。'),
        ('2', '打印机 Bambu Lab X1 Carbon 0.4 nozzle\n耗材 PETG（例如 Bambu PETG Basic）\n工艺 0.20mm Standard @BBL X1C\n打印板 纹理 PEI（光面 PEI 要先涂胶）'),
        ('3', '工艺 → 全局：墙层数 5，顶部壳体层数 6，\n底部壳体层数 6；稀疏填充密度按左边\n每盘的全局填充，40% 时图案选“螺旋体”；\n其他 → Brim类型 选“无brim”。'),
        ('4', '第 2 盘：点选被动端底板（最大的圆盘），\n工艺切到“对象”，稀疏填充密度 40%，\n稀疏填充图案“螺旋体”。'),
        ('5', '不加支撑。点“切片单盘”，再点“打印单盘”发给\n打印机；用 microSD 卡的话，点它旁边的小箭头\n选“导出单盘切片文件”，把存下的 .gcode.3mf\n拷进卡里，在打印机屏幕上选它打印。'),
    ]
    y = 0.785
    for num_, body in steps:
        fig.text(tx, y, num_, fontsize=12, color='#b4561f', ha='left', va='top', weight='bold')
        fig.text(tx + 0.016, y, body, fontsize=11.5, color=INK2, ha='left', va='top', linespacing=1.6)
        y -= 0.045 + 0.0315 * body.count('\n') + 0.012
    fig.savefig(path, facecolor='white', metadata={'Software': None})
    plt.close(fig)


# ———————————— 主程序 ————————————
def load_parts():
    """读入 udi1.py 导出的各零件 STL，检查网格"""
    meshes = {k: trimesh.load(os.path.join(ROOT, 'stl', f'{k}.stl')) for k in udi1.PRINT}
    for k, m in meshes.items():
        assert m.is_watertight and m.is_winding_consistent and m.volume > 0, f'{k}.stl 网格有问题'
        assert abs(m.bounds[0][2]) < 1e-6, f'{k}.stl 没有落在 z = 0'
    return meshes


def emit(out_dir, base, meshes, proj, placed, W, H, gap, title, label, pr=None, stl=True):
    """复核一盘，写出 3MF（和同样排版的 STL），打印摘要；返回占地尺寸"""
    err = verify(placed, W, H, gap, pr)
    if err:
        raise SystemExit('排版复核失败：' + err)
    u = unary_union([p['poly'] for p in placed])
    x0, y0, x1, y1 = u.bounds
    gmin = f"{min(a['poly'].distance(b['poly']) for a, b in itertools.combinations(placed, 2)):.2f} mm" if len(placed) > 1 else '—'
    pieces = [placed_mesh(meshes[p['key']], p) for p in placed]
    z = np.array([[m.bounds[0][2], m.bounds[1][2]] for m in pieces])
    path = os.path.join(out_dir, base + '.3mf')
    write_3mf(path, meshes, placed, title, thumbnail(placed, W, H, proj, pr))
    if stl:
        write_stl(os.path.join(out_dir, base + '.stl'), pieces,
                  f'UDI-1 print parts, {len(placed)} pcs, layout {x1 - x0:.0f}x{y1 - y0:.0f} mm on {W:g}x{H:g} bed')
    keep = ''
    if pr:
        keep = f'，离前沿 {y0:.1f} mm，离禁放区 {min(u.distance(box(*e)) for e in pr["exclude"]):.1f} mm'
    print(f'{label}：{len(placed)} 件，占地 {x1 - x0:.1f} × {y1 - y0:.1f} mm（平台 {W:g} × {H:g}），最小间距 {gmin}{keep}，'
          f'高 {z[:, 1].max():.1f} mm，最低点 z = {round(z[:, 0].min(), 3) + 0.0:.3f}')
    for p, name in named(placed):
        print(f'  {name:24s} 转 {p["ang"]:3d}°  中心 ({p["tx"]:6.1f}, {p["ty"]:6.1f})')
    print('  写出', os.path.relpath(path, ROOT) + (' 和 .stl' if stl else ''))
    return x1 - x0, y1 - y0


def main():
    ap = argparse.ArgumentParser(description='把 UDI-1 全部打印件合成打印文件')
    ap.add_argument('--printer', choices=sorted(PRINTERS), help='只排这台打印机：x1c = 拓竹 X1C（分两盘）')
    ap.add_argument('--bed', help='按任意平台排，例如 256x256：一盘放不下就分几盘（不考虑禁放区和冲刷线）')
    ap.add_argument('--gap', type=float, default=8.0, help='零件间距 mm（默认 8）')
    ap.add_argument('--out', help='输出目录（默认 dock/stl；给了就不出排版图）')
    a = ap.parse_args()
    if a.printer and a.bed:
        ap.error('--printer 和 --bed 只能给一个')
    out_dir = a.out or os.path.join(ROOT, 'stl')
    os.makedirs(out_dir, exist_ok=True)
    meshes = load_parts()
    items = [k for k, (qty, _, _) in udi1.PRINT.items() for _ in range(qty)]
    proj = {k: projection(m) for k, m in meshes.items()}
    pk = Packer({k: outline(g) for k, g in proj.items()}, a.gap)
    figs = not a.out

    if a.bed:   # 任意平台：一盘放得下就一盘，放不下就分几盘
        W, H = (float(x) for x in a.bed.lower().split('x'))
        one = pk.compact(items, min(W, H))
        plates = [one[1]] if one else pk.plates(items, W, H)
        many = len(plates) > 1
        for n, placed in enumerate(plates, 1):
            center(placed, W, H)
            side = [g for g, ks in GROUPS if all(p['key'] in ks for p in placed)]
            tag = f'第 {n}/{len(plates)} 盘' + (f'，{side[0]}' if side else '')
            emit(out_dir, f'udi1_all_parts_{W:g}x{H:g}' + (f'_{n}' if many else ''), meshes, proj, placed, W, H, a.gap,
                 f'UDI-1 通用对接接口 打印件 {len(placed)} 件' + (f'（{tag}）' if many else ''), tag)
        return

    if not a.printer:   # 默认：9 件排进尽量小的正方形，放在 300 × 300 平台中央
        W, H = DEFAULT_BED
        one = pk.compact(items, min(W, H))
        if not one:
            raise SystemExit(f'{W:g} × {H:g} 平台一盘放不下')
        placed = one[1]
        center(placed, W, H)
        size = emit(out_dir, 'udi1_all_parts', meshes, proj, placed, W, H, a.gap,
                    f'UDI-1 通用对接接口 打印件 {len(placed)} 件', f'{W:g} × {H:g} 平台一盘')
        if figs:
            img = os.path.join(ROOT, 'img', '08_打印排版.png')
            figure(img, placed, W, H, size, a.gap, proj)
            print('  写出', os.path.relpath(img, ROOT))

    for name in [a.printer] if a.printer else list(PRINTERS):   # 已知打印机：按 split 分盘
        pr = PRINTERS[name]
        W, H = pr['bed']
        listed = {k for s in pr['split'] if s for k in s}
        groups = [[k for k in items if (k in s if s else k not in listed)] for s in pr['split']]
        plates = [pk.fit(g, pr) for g in groups]
        for n, placed in enumerate(plates, 1):
            g, over = plate_infill(placed)
            rule = f'全局填充 {g}%' + ''.join(f'，{nm.split()[0]}单独 {v}%' for nm, v in over)
            emit(out_dir, f'{pr["file"]}_{n}', meshes, proj, placed, W, H, a.gap,
                 f'UDI-1 通用对接接口 打印件 {len(placed)} 件（{pr["label"]} 第 {n}/{len(plates)} 盘；{rule}）',
                 f'{pr["label"]} 第 {n}/{len(plates)} 盘（{rule}）', pr=pr, stl=False)
        if figs:
            img = os.path.join(ROOT, 'img', pr['fig'])
            figure_printer(img, plates, pr, a.gap, proj)
            print('  写出', os.path.relpath(img, ROOT))


if __name__ == '__main__':
    main()
