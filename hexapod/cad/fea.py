# 塑料结构件的体素有限元粗算（线弹性，8 节点六面体，代数多重网格预条件的共轭梯度）。用来比较方案、找薄弱处，不能代替实物试验。
# 用法：python fea.py [零件名 ...] [--h 体素边长]      默认算全部受力件
# 假设：离表面 1.2 mm 以内（外壁、顶底层）按实心 PETG 算（E = 1900 MPa），里面按 15% 填充算（刚度取实心的 4%）；许用强度层内 40 MPa、层间 20 MPa（偏保守）。
#       舵机最大扭矩按 25 kg·cm = 2.5 N·m（用户的舵机型号还没确认，按同尺寸双轴总线舵机的上限取）。
import sys, time
import numpy as np
import scipy.sparse as sp
from scipy.ndimage import distance_transform_edt
import pyamg
import shapely
from shapely.geometry import Polygon
import manifold3d as m3
import trimesh, tempfile, os
import cadquery as cq
import libot
from libot import P

E, NU, S_IN, S_Z = 1900.0, 0.38, 40.0, 20.0
WALL, INFILL, E_CORE, RHO = 1.2, 0.15, 0.04, 1.27   # 外壁厚 mm、填充率、填充的相对刚度、密度 g/cm³
T = 2500.0            # 舵机最大扭矩 N·mm


def manifold(wp):
    f = os.path.join(tempfile.gettempdir(), f'_fea_{os.getpid()}.stl')
    cq.exporters.export(wp, f, tolerance=0.05, angularTolerance=0.3)
    t = trimesh.load(f); os.remove(f)
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(t.vertices, np.float32), tri_verts=np.asarray(t.faces, np.uint32)))


def voxelize(wp, h):
    m = manifold(wp); b = m.bounding_box(); lo, hi = np.array(b[:3]), np.array(b[3:])
    n = np.ceil((hi - lo) / h - 1e-6).astype(int); org = (lo + hi) / 2 - n * h / 2
    X, Y = np.meshgrid(org[0] + (np.arange(n[0]) + .5) * h, org[1] + (np.arange(n[1]) + .5) * h, indexing='ij')
    vox = np.zeros(n, bool)
    for k in range(n[2]):
        polys = m.slice(float(org[2] + (k + .5) * h)).to_polygons()
        if not polys: continue
        g = None                                       # 偶奇规则
        for p in polys:
            q = Polygon(p).buffer(0); g = q if g is None else g.symmetric_difference(q)
        vox[:, :, k] = shapely.contains_xy(g, X, Y)
    return vox, org


def ke_matrix(h):
    """单位弹性六面体刚度（2×2×2 高斯积分）和中心应变矩阵"""
    lam, mu = E * NU / (1 + NU) / (1 - 2 * NU), E / 2 / (1 + NU)
    D = np.diag([2 * mu] * 3 + [mu] * 3); D[:3, :3] += lam
    c = np.array([[i, j, k] for i in (0, 1) for j in (0, 1) for k in (0, 1)]) * 2 - 1
    def B(x):
        N = np.array([[c[a, d] / 8 * np.prod([1 + c[a, e] * x[e] for e in range(3) if e != d]) for d in range(3)] for a in range(8)]) * 2 / h
        b = np.zeros((6, 24))
        for a in range(8):
            dx, dy, dz = N[a]
            b[:, 3 * a:3 * a + 3] = [[dx, 0, 0], [0, dy, 0], [0, 0, dz], [dy, dx, 0], [0, dz, dy], [dz, 0, dx]]
        return b
    g = 1 / np.sqrt(3)
    # 非协调模式太繁琐；用选择性减缩积分减轻弯曲锁死
    K = np.zeros((24, 24)); Dv = np.zeros((6, 6)); Dv[:3, :3] = lam; Dm = D - Dv
    for x in c * g: b = B(x); K += b.T @ Dm @ b * h ** 3 / 8
    b = B((0, 0, 0)); K += b.T @ Dv @ b * h ** 3
    return K, B((0, 0, 0)), D


class Model:
    def __init__(self, wp, h):
        self.h = h; self.vox, self.org = voxelize(wp, h)
        lab_e = np.argwhere(self.vox); n = np.array(self.vox.shape) + 1
        off = np.array([[i, j, k] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        idx = lambda a: a[..., 0] * n[1] * n[2] + a[..., 1] * n[2] + a[..., 2]
        en = idx(lab_e[:, None, :] + off[None]); uniq, inv = np.unique(en, return_inverse=True); self.en = inv.reshape(en.shape)
        g = np.stack([uniq // (n[1] * n[2]), uniq // n[2] % n[1], uniq % n[2]], 1); self.xyz = self.org + g * h
        self.ce = self.org + (lab_e + .5) * h
        dist = distance_transform_edt(np.pad(self.vox, 1))[1:-1, 1:-1, 1:-1][self.vox] * h
        self.shell = dist - h / 2 < WALL - 0.05; self.fac = np.where(self.shell, 1.0, E_CORE)
        self.mass = h ** 3 / 1000 * RHO * (self.shell.sum() + INFILL * (~self.shell).sum())
        K, self.B, self.D = ke_matrix(h); ed = (self.en[:, :, None] * 3 + np.arange(3)).reshape(len(en), 24); self.ed = ed
        self.nd = 3 * len(uniq); r = np.repeat(ed, 24, 1).ravel(); c = np.tile(ed, (1, 24)).ravel()
        self.K = sp.csr_matrix((np.multiply.outer(self.fac, K.ravel()).ravel(), (r, c)), shape=(self.nd, self.nd))

    def iface(self, mask, center):
        """RBE3 型界面：节点组的平均平移、平均转动 → 6 × ndof 矩阵；转置就是把集中力、力矩分配到节点"""
        i = np.nonzero(mask)[0]; assert len(i) > 6, '界面节点太少'
        if len(i) > 150: i = i[np.linspace(0, len(i) - 1, 150).astype(int)]   # 稠密块太大会拖垮求解，均匀抽 150 个节点就够
        x = self.xyz[i] - np.asarray(center, float); G = np.zeros((3 * len(i), 6))
        for d in range(3): G[d::3, d] = 1
        G[1::3, 3], G[2::3, 3] = -x[:, 2], x[:, 1]; G[0::3, 4], G[2::3, 4] = x[:, 2], -x[:, 0]; G[0::3, 5], G[1::3, 5] = -x[:, 1], x[:, 0]
        Q = np.linalg.pinv(G); idof = (i[:, None] * 3 + np.arange(3)).ravel()
        R = np.eye(3 * len(i)) - G @ Q                      # 舵机、舵盘是刚性的：惩罚节点组偏离刚体运动的部分
        self.K = self.K + sp.csr_matrix((3e3 * R.ravel(), (np.repeat(idof, len(idof)), np.tile(idof, len(idof)))), shape=self.K.shape)
        cols = (i[:, None] * 3 + np.arange(3)).ravel()
        return sp.csr_matrix((Q.ravel(), (np.repeat(np.arange(6), len(cols)), np.tile(cols, 6))), shape=(6, self.nd))

    def solve(self, fixes, loads):
        """fixes: [(iface, 约束分量列表)]；loads: [(iface, 6 维广义力)]"""
        f = sum(np.asarray(q.T @ np.asarray(v, float)).ravel() for q, v in loads)
        key = id(fixes)
        if getattr(self, '_key', None) != key:                       # 同一组约束只建一次多重网格
            C = sp.vstack([q[d] for q, d in fixes]).tocsr(); kp = 1e5
            w = np.concatenate([[1.0 if j < 3 else 400.0 for j in d] for _, d in fixes]) * kp   # 平移 N/mm，转动 N·mm/rad
            A = (self.K + C.T @ sp.diags(w) @ C).tocsr()
            x = self.xyz - self.xyz.mean(0); Z = np.zeros((self.nd, 6))                          # 近零空间：6 个刚体模式
            for d in range(3): Z[d::3, d] = 1
            Z[1::3, 3], Z[2::3, 3] = -x[:, 2], x[:, 1]; Z[0::3, 4], Z[2::3, 4] = x[:, 2], -x[:, 0]; Z[0::3, 5], Z[1::3, 5] = -x[:, 1], x[:, 0]
            self._ml = pyamg.smoothed_aggregation_solver(sp.bsr_matrix(A, blocksize=(3, 3)), B=Z, strength=('symmetric', {'theta': 0.05}), max_coarse=300)
            self._key = key
        res = []
        u = self._ml.solve(f, tol=1e-5, accel='cg', maxiter=400, residuals=res)
        s = u[self.ed] @ self.B.T @ self.D
        return u, s, len(res)


def report(name, case, mdl, u, s, it, build, skip, tip=None):
    """skip: 单元中心掩码，去掉载荷和螺丝孔边（应力奇异、体素锯齿）；build: 打印方向单位向量"""
    vm = np.sqrt(.5 * ((s[:, 0] - s[:, 1]) ** 2 + (s[:, 1] - s[:, 2]) ** 2 + (s[:, 2] - s[:, 0]) ** 2) + 3 * (s[:, 3:] ** 2).sum(1))
    n = np.asarray(build, float); n /= np.linalg.norm(n)
    sn = s[:, 0] * n[0] ** 2 + s[:, 1] * n[1] ** 2 + s[:, 2] * n[2] ** 2 + 2 * (s[:, 3] * n[0] * n[1] + s[:, 4] * n[1] * n[2] + s[:, 5] * n[2] * n[0])
    k = ~skip & mdl.shell; a, b = np.percentile(vm[k], 99.9), np.percentile(sn[k], 99.9)
    iw = np.nonzero(k)[0][np.argmax(vm[k])]
    d = np.abs(u.reshape(-1, 3)).max(0)
    sf = min(S_IN / a, S_Z / max(b, 1e-3))
    if not getattr(mdl, '_said', 0): print(f'—— {name}：单元 {len(mdl.ce)}，估计打印重量 {mdl.mass:.1f} g'); mdl._said = 1
    print(f'{name:9s} {case:26s} 等效应力 {a:5.1f}  层间拉应力 {b:5.1f} MPa  安全系数 {sf:4.1f}  最大位移 {np.linalg.norm(u.reshape(-1, 3), axis=1).max():.2f} mm  危险点 {np.round(mdl.ce[iw], 0)}  ({it} 次)', flush=True)
    return sf


R = lambda x, i, j, c: np.hypot(x[:, i] - c[0], x[:, j] - c[1])


def horn_nodes(m, ax, side, c, near=2.6):
    """舵盘 4 颗螺丝周围的节点（ax：轴向 0/1/2，c：另外两轴的轴心坐标）"""
    i, j = [q for q in range(3) if q != ax]; x = m.xyz; k = np.zeros(len(x), bool)
    for d in ((7, 0), (-7, 0), (0, 7), (0, -7)): k |= R(x, i, j, (c[0] + d[0], c[1] + d[1])) < near
    return k & (side * x[:, ax] > P['arm_in'] - .6)


def horn_skip(m, ax, side, c, r=9.6):
    i, j = [q for q in range(3) if q != ax]; return (R(m.ce, i, j, c) < r) & (side * m.ce[:, ax] > P['arm_in'] - .6)


def run_cross_u(h):
    m = Model(libot.cross_u(), h); cx, cz = (P['cu_px'], 0), (0, P['cu_pz']); a = P['arm_in'] + 1
    fm, fa = m.iface(horn_nodes(m, 0, -1, cx), (-a, cx[0], 0)), m.iface(horn_nodes(m, 0, 1, cx), (a, cx[0], 0))
    lm, la = m.iface(horn_nodes(m, 2, 1, cz), (0, cz[1], a)), m.iface(horn_nodes(m, 2, -1, cz), (0, cz[1], -a))
    fix = [(fm, [0, 1, 2, 3, 4, 5]), (fa, [0, 1, 2, 4, 5])]     # 主舵盘全固定；副舵盘只能绕轴转
    skip = sum(horn_skip(m, ax, s, c) for ax, c in ((0, cx), (2, cz)) for s in (1, -1)).astype(bool)
    n = (1, 0, 1); d = 90.0; Fv, Fl = T / d, T / (42 + d); r = []
    r.append(report('十字U架', f'股舵机堵转（足端 {Fv:.0f} N）', m, *m.solve(fix, [(lm, [Fv / 2, 0, 0, 0, 0, -T]), (la, [Fv / 2, 0, 0, 0, 0, 0])]), n, skip))
    My, Mx = Fl * 100, Fl * d; f = 1 / (2 * a)
    r.append(report('十字U架', f'髋舵机堵转（侧推 {Fl:.0f} N）', m, *m.solve(fix, [(lm, [My * f, -Mx * f, Fl, 0, 0, 0]), (la, [-My * f, Mx * f, 0, 0, 0, 0])]), n, skip))
    return r


def run_tibia(h):
    m = Model(libot.tibia(), h); a = P['arm_in'] + 1; tip = P['tb_tip_c']; c = (0, 0)
    fm, fa = m.iface(horn_nodes(m, 0, 1, c), (a, 0, 0)), m.iface(horn_nodes(m, 0, -1, c), (-a, 0, 0)); L = tip + 9
    ld = m.iface((np.hypot(m.xyz[:, 0], m.xyz[:, 1]) < 7) & (m.xyz[:, 2] > tip - 1), (0, 0, L))
    fix = [(fm, [0, 1, 2, 3, 4, 5]), (fa, [0, 1, 2, 4, 5])]; skip = horn_skip(m, 0, 1, c) | horn_skip(m, 0, -1, c) | (m.ce[:, 2] > tip - 6)
    n = (0, 1, 0); Fv = T / L
    return [report('小腿', f'膝舵机堵转（足端 {Fv:.0f} N）', m, *m.solve(fix, [(ld, [0, Fv, 0, 0, 0, 0])]), n, skip),
            report('小腿', '足端侧推 20 N', m, *m.solve(fix, [(ld, [20, 0, 0, 0, 0, 0])]), n, skip),
            report('小腿', '落地冲击 轴向 80 N', m, *m.solve(fix, [(ld, [0, 0, -80, 0, 0, 0])]), n, skip)]


def run_link_c(h):
    m = Model(libot.link_c(), h); x = m.xyz
    def grp(sz, pts=(( 1, -10, 9.6), (1, -17, 16.6), (1, -3, 16.6), (-1, -2.5, 9.5), (-1, -17.5, 9.5)), arr=x):
        k = np.zeros(len(arr), bool)
        for s, y, z in pts: k |= (np.hypot(arr[:, 1] - y, arr[:, 2] - sz * z) < 2.6) & (s * arr[:, 0] > 19)
        return k
    f, l = m.iface(grp(1), (0, -10, 13)), m.iface(grp(-1), (0, -10, -13)); skip = grp(1, arr=m.ce) | grp(-1, arr=m.ce)
    fix = [(f, [0, 1, 2, 3, 4, 5])]; n = (0, 1, 0)
    return [report('侧C支架', '膝舵机堵转', m, *m.solve(fix, [(l, [0, 25, 0, T, 0, 0])]), n, skip),
            report('侧C支架', '足端侧推 20 N', m, *m.solve(fix, [(l, [20, 0, 0, 0, 20 * 121, 20 * 100])]), n, skip)]


def run_body_top(h):
    m = Model(libot.body_plate(True), h); x = m.xyz; d = P['dock_r'] / 2 ** .5; W = 3.0 * 9.81 * 3
    pads = [m.iface(np.hypot(x[:, 0] - i * d, x[:, 1] - j * d) < 5, (i * d, j * d, 2)) for i in (1, -1) for j in (1, -1)]
    fix = [(pads[0], [0, 1, 2])] + [(p, [2]) for p in pads[1:]] + [(pads[3], [0, 1])]; ld, skip = [], np.zeros(len(m.ce), bool)
    for i in (1, -1):
        for j in (1, -1): skip |= np.hypot(m.ce[:, 0] - i * d, m.ce[:, 1] - j * d) < 5.5
        for g in ([(57, 7), (57, -7), (50, 0)], [(52.07, 67.4), (42.17, 77.3), (42.17, 67.4)], [(52.07, -67.4), (42.17, -77.3), (42.17, -67.4)]):
            k = np.zeros(len(x), bool)
            for q in g: k |= np.hypot(x[:, 0] - i * q[0], x[:, 1] - q[1]) < 2.6; skip |= np.hypot(m.ce[:, 0] - i * q[0], m.ce[:, 1] - q[1]) < 3.2
            c = np.mean(g, 0); ld.append((m.iface(k, (i * c[0], c[1], 2)), [0, 0, -W / 6, 0, 0, 0]))
    return [report('机身上板', f'对接吊起整机 3 kg × 3 g（{W:.0f} N）', m, *m.solve(fix, ld), (0, 0, 1), skip)]


RUN = {'cross_u': (run_cross_u, .6), 'tibia': (run_tibia, .6), 'link_c': (run_link_c, .6), 'body_top': (run_body_top, .8)}

if __name__ == '__main__':
    a = sys.argv[1:]; h = None
    if '--h' in a: i = a.index('--h'); h = float(a[i + 1]); del a[i:i + 2]
    for k in a or RUN:
        t = time.time(); RUN[k][0](h or RUN[k][1]); print(f'  {k} 用时 {time.time() - t:.0f} s', flush=True)
