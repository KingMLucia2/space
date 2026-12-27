# 装配复核和出图：把塑料件放回商家的装配体，检查干涉、螺丝孔位、关节活动范围，并渲染整机图、单腿爆炸图。
# 商家图纸不放进仓库，要自己给出 STEP 路径（默认 D:\26年大创\参考资料\Libot六足机器人\六足机器人.STEP）。
# 用法：python check.py [fit|sweep|img ...] [--step 路径]      不写就三项都做，约 1 分钟
import collections, os, re, sys
import numpy as np
import trimesh, manifold3d as m3
import libot

HERE = os.path.dirname(os.path.abspath(__file__))
STEP = r'D:\26年大创\参考资料\Libot六足机器人\六足机器人.STEP'
# 商家零件：按体积认（名称是 GBK 编码，不同软件读出来不一样）
VOL = {'diban': 23040, 'crossU': 7420, 'horn_aux': 762, 'horn_main': 752, 'servo': 31790, 'leg': 6100, 'deco': 1520, 'cbr': 4260, 'foot': 4820, 'pad': 860}
SCREW = [('M2¡Á5', 's_M2'), ('cross recessed', 's_M2'), ('M3¡Á4', 's_M3'), ('M3X6', 's_M3'), ('M3X10', 's_M3x10'), ('NUT', 'nut'), ('M3¡Á6', 's_M3t')]
COL = dict(servo=(.18, .18, .2), horn_aux=(.95, .95, .95), horn_main=(.86, .86, .86), pad=(.1, .1, .1), cross_u=(.95, .5, .12), link_c=(.86, .3, .24), tibia=(.3, .56, .85), body_top=(.66, .72, .8), body_bottom=(.5, .56, .66))


def load(path):
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TDocStd import TDocStd_Document
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool as ST
    from OCP.TDF import TDF_LabelSequence, TDF_Label
    from OCP.TDataStd import TDataStd_Name
    from OCP.TopLoc import TopLoc_Location
    from OCP.GProp import GProp_GProps
    from OCP.BRepGProp import BRepGProp
    import tempfile, shutil
    t = os.path.join(tempfile.gettempdir(), 'libot_asm.step'); shutil.copy(path, t)      # OCC 在 Windows 上不认中文路径
    r = STEPCAFControl_Reader(); r.SetNameMode(True); assert r.ReadFile(t) == 1, path; doc = TDocStd_Document(TCollection_ExtendedString('d')); r.Transfer(doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()); shapes, kinds, inst = {}, {}, []
    nm = lambda l: (lambda a: a.Get().ToExtString() if l.FindAttribute(TDataStd_Name.GetID_s(), a) else '')(TDataStd_Name())
    def kind(l, sh):
        n = nm(l)
        for k, v in SCREW:
            if k in n: return v
        if 'GB_' in n: return 's_M2' if 'M2' in n else 's_M3'
        g = GProp_GProps(); BRepGProp.VolumeProperties_s(sh, g); v = g.Mass(); return min(VOL, key=lambda k: abs(VOL[k] / v - 1))
    def walk(l, loc, path):
        if ST.IsAssembly_s(l):
            s = TDF_LabelSequence(); ST.GetComponents_s(l, s)
            for i in range(1, s.Length() + 1): c = s.Value(i); ref = TDF_Label(); ST.GetReferredShape_s(c, ref); walk(ref, loc.Multiplied(ST.GetLocation_s(c)), path + [i])
        else:
            n = nm(l)
            if n not in kinds: sh = ST.GetShape_s(l); k = kind(l, sh); kinds[n] = k; shapes.setdefault(k, sh)
            T = loc.Transformation(); inst.append(dict(k=kinds[n], path=path, m=np.array([[T.Value(i, j) for j in range(1, 5)] for i in range(1, 4)] + [[0, 0, 0, 1]])))
    s = TDF_LabelSequence(); st.GetFreeShapes(s)
    for i in range(1, s.Length() + 1): walk(s.Value(i), TopLoc_Location(), [])
    return shapes, inst


def tess(sh, tol=.1, ang=.4):
    import cadquery as cq
    v, f = cq.Shape.cast(sh).tessellate(tol, ang); return np.array([p.toTuple() for p in v]), np.array(f)


def man(V, F):
    t = trimesh.Trimesh(V, F, process=False); t.merge_vertices(digits_vertex=4); t.update_faces(t.nondegenerate_faces()); t.remove_unreferenced_vertices()
    return m3.Manifold(m3.Mesh(vert_properties=np.asarray(t.vertices, np.float32), tri_verts=np.asarray(t.faces, np.uint32)))


T4 = lambda R, t: np.vstack([np.hstack([np.array(R, float), np.array(t, float).reshape(3, 1)]), [0, 0, 0, 1]])
L_TIB = T4([[0, 1, 0], [-1, 0, 0], [0, 0, 1]], [20, 28, -109.58])          # 小腿局部 → 原腿侧板局部
L_TOP, L_BOT = T4([[1, 0, 0], [0, 0, 1], [0, -1, 0]], [98.6, 0, -86.44]), T4([[-1, 0, 0], [0, 0, -1], [0, -1, 0]], [98.6, 2, -86.44])
tr = lambda m, M: m.transform(np.asarray(M[:3, :4], float))


class Asm:
    def __init__(self, path):
        self.sh, self.inst = load(path); c = collections.Counter(i['k'] for i in self.inst)
        assert (c['servo'], c['crossU'], c['cbr'], c['leg'], c['diban']) == (18, 6, 6, 12, 2), c
        self.leg_of = lambda i: i['path'][0] if len(i['path']) > 1 else None
        self.legs = sorted({self.leg_of(i) for i in self.inst} - {None}); out = []
        ds = sorted([i for i in self.inst if i['k'] == 'diban'], key=lambda d: d['m'][1, 3]); out += [('body_bottom', ds[0]['m'] @ L_BOT, None), ('body_top', ds[1]['m'] @ L_TOP, None)]
        for L in self.legs:
            G = [i for i in self.inst if self.leg_of(i) == L]; out += [('cross_u', i['m'], L) for i in G if i['k'] == 'crossU'] + [('link_c', i['m'], L) for i in G if i['k'] == 'cbr']
            a, b = [i for i in G if i['k'] == 'leg']; h = a if (np.linalg.inv(a['m']) @ b['m'])[1, 3] > 0 else b; out.append(('tibia', h['m'] @ L_TIB, L))
        self.new = out; self.NT = {k: tess(f[0]().val().wrapped, .06, .3) for k, f in libot.PARTS.items()}; self.VT = {k: tess(s, .15, .5) for k, s in self.sh.items()}
        self.MN, self.MV = {k: man(*v) for k, v in self.NT.items()}, {k: man(*v) for k, v in self.VT.items()}


def fit(A):
    """静态干涉。已知并允许的：舵盘 1 mm（原图纸自带）、螺丝头座面 ≤ 0.3 mm、脚端螺母内移、装饰板螺丝（已取消）"""
    keep = ('servo', 'horn_main', 'horn_aux', 'pad', 's_M2', 's_M3', 's_M3x10', 'nut'); P = [(n, tr(A.MN[n], M)) for n, M, _ in A.new]; B = [(i['k'], tr(A.MV[i['k']], i['m'])) for i in A.inst if i['k'] in keep]
    R = collections.defaultdict(list); bb = lambda m: np.array(m.bounding_box()).reshape(2, 3); hit = lambda a, b: (bb(a)[0] <= bb(b)[1]).all() and (bb(b)[0] <= bb(a)[1]).all()
    for x, (n, a) in enumerate(P):
        for k, b in B + P[:x]:
            if hit(a, b):
                v = (a ^ b).volume()
                if v > .02: R[(n, k)].append(v)
    allow = {('cross_u', 'horn_aux'): 200, ('cross_u', 'horn_main'): 200, ('tibia', 'horn_aux'): 200, ('tibia', 'horn_main'): 200, ('cross_u', 's_M2'): 1, ('link_c', 's_M2'): 3, ('tibia', 's_M2'): 21, ('tibia', 'nut'): 22}; bad = 0
    for k, v in sorted(R.items()): ok = max(v) <= allow.get(k, 0); bad += not ok; print(f'  {k[0]:11s} × {k[1]:10s} {len(v):3d} 处，最大 {max(v):6.2f} mm³  {"已知" if ok else "<<< 干涉"}')
    print(f'未预期的干涉：{bad} 处'); return bad


def sweep(A, step=3):
    def rot(p, d, a): d = d / np.linalg.norm(d); K = np.array([[0, -d[2], d[1]], [d[2], 0, -d[0]], [-d[1], d[0], 0]]); R = np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K; return T4(R, p - R @ p)
    vol = lambda X, Y: sum((a ^ b).volume() for a in X for b in Y)
    def rng(X, Y, ax):
        b0 = vol(X, Y); out = []
        for s in (1, -1):
            a = 0
            while a < 170 and vol([tr(x, rot(*ax, np.radians(s * (a + step)))) for x in X], Y) <= b0 + 3: a += step
            out.append(s * a)
        return out
    L = A.legs[0]; G = [i for i in A.inst if A.leg_of(i) == L]; X = next(i for i in G if i['k'] == 'crossU')['m']; g = collections.defaultdict(list)
    for i in G:
        y = (np.linalg.inv(X) @ i['m'] @ np.r_[A.VT[i['k']][0].mean(0), 1])[1]
        if i['k'] == 'servo': g['coxa' if y < 0 else 'far'].append(tr(A.MV['servo'], i['m']))
        if i['k'] == 'pad': g['pad'].append(tr(A.MV['pad'], i['m']))
    ax = lambda y, d: ((X @ np.r_[0, y, 0, 1])[:3], X[:3, :3] @ np.array(d, float)); res = {}
    for tag in ('原金属', '塑料'):
        o = lambda *k: [tr(A.MV[i['k']], i['m']) for i in G if i['k'] in k]; n = lambda k, l=L: [tr(A.MN[m], M) for m, M, q in A.new if m == k and q == l]; old = tag == '原金属'
        cr, li, ti = (o('crossU'), o('cbr'), o('leg', 'foot', 'deco')) if old else (n('cross_u'), n('link_c'), n('tibia')); bd = [tr(A.MV['diban'], i['m']) for i in A.inst if i['k'] == 'diban'] if old else n('body_top', None) + n('body_bottom', None)
        far = li + g['far']; res[tag] = r = dict(膝=rng(ti + g['pad'], far + cr, ax(97.3, (0, 0, 1))), 股=rng(far, cr + g['coxa'], ax(22, (0, 0, 1))), 髋=rng(cr + far, bd + g['coxa'], ax(-20, (1, 0, 0)))); print(f'  {tag}：', '  '.join(f'{k} {v[1]}~+{v[0]}°' for k, v in r.items()), flush=True)
    bad = any(abs(v) < 90 for r in res['塑料'].values() for v in r); print('活动范围：', '<<< 有关节不到 ±90°' if bad else '三个关节都超过 ±90°'); return bad


def render(items, path, view, up, size=(1600, 1000), zoom=1.2, labels=(), scale=None, center=None):
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    ren = vtk.vtkRenderer(); ren.SetBackground(1, 1, 1)
    for V, F, M, col in items:
        V = V @ M[:3, :3].T + M[:3, 3]; pd = vtk.vtkPolyData(); p = vtk.vtkPoints(); p.SetData(numpy_to_vtk(V, deep=1)); pd.SetPoints(p); ca = vtk.vtkCellArray(); ca.SetCells(len(F), numpy_to_vtkIdTypeArray(np.hstack([np.full((len(F), 1), 3), F]).astype(np.int64).ravel(), deep=1)); pd.SetPolys(ca)
        cl = vtk.vtkCleanPolyData(); cl.SetInputData(pd); n = vtk.vtkPolyDataNormals(); n.SetInputConnection(cl.GetOutputPort()); n.SetFeatureAngle(30); mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(n.GetOutputPort()); mp.ScalarVisibilityOff(); a = vtk.vtkActor(); a.SetMapper(mp); q = a.GetProperty(); q.SetColor(*col); q.SetAmbient(.28); q.SetDiffuse(.74); ren.AddActor(a)
        fe = vtk.vtkFeatureEdges(); fe.SetInputConnection(cl.GetOutputPort()); fe.SetFeatureAngle(30); fe.ManifoldEdgesOff(); fe.NonManifoldEdgesOff(); fe.ColoringOff(); em = vtk.vtkPolyDataMapper(); em.SetInputConnection(fe.GetOutputPort()); em.ScalarVisibilityOff(); ea = vtk.vtkActor(); ea.SetMapper(em); ea.GetProperty().SetColor(.1, .1, .12); ea.GetProperty().SetLineWidth(1.2); ren.AddActor(ea)
    for txt, pos in labels:
        t = vtk.vtkBillboardTextActor3D(); t.SetInput(txt); t.SetPosition(*pos); t.SetForceOpaque(1); w = t.GetTextProperty(); w.SetFontFamily(vtk.VTK_FONT_FILE); w.SetFontFile(r'C:\Windows\Fonts\msyh.ttc'); w.SetFontSize(24); w.SetColor(.1, .1, .12); w.SetBackgroundColor(1, 1, .9); w.SetBackgroundOpacity(.9); w.SetJustificationToCentered(); ren.AddActor(t)
    c = ren.GetActiveCamera(); c.ParallelProjectionOn(); b = ren.ComputeVisiblePropBounds(); ctr = np.array([(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2]) if center is None else np.array(center); v = np.array(view, float); v /= np.linalg.norm(v)
    c.SetFocalPoint(*ctr); c.SetPosition(*(ctr + v * 1500)); c.SetViewUp(*up); ren.ResetCamera(); c.Zoom(zoom); ren.ResetCameraClippingRange(); w = vtk.vtkRenderWindow(); w.SetOffScreenRendering(1); w.SetMultiSamples(8); w.SetSize(*size); w.AddRenderer(ren); w.Render()
    g = vtk.vtkWindowToImageFilter(); g.SetInput(w); g.ReadFrontBufferOff(); g.Update(); wr = vtk.vtkPNGWriter(); wr.SetWriteToMemory(1); wr.SetInputConnection(g.GetOutputPort()); wr.Write()
    from vtk.util.numpy_support import vtk_to_numpy
    open(path, 'wb').write(vtk_to_numpy(wr.GetResult()).tobytes()); w.Finalize(); print('  写出', path)


def img(A):
    d = os.path.join(HERE, '..', 'img'); os.makedirs(d, exist_ok=True); hard = ('servo', 'horn_main', 'horn_aux', 'pad'); scr = ('s_M2', 's_M3', 's_M3x10', 'nut'); gold = (.78, .7, .3)
    it = [(*A.NT[n], M, COL[n]) for n, M, _ in A.new] + [(*A.VT[i['k']], i['m'], COL[i['k']]) for i in A.inst if i['k'] in hard]; render(it, os.path.join(d, '01_整机.png'), (1, 1.5, .9), (0, 1, 0))
    L = A.legs[0]; X = next(i for i in A.inst if A.leg_of(i) == L and i['k'] == 'crossU')['m']; XI = np.linalg.inv(X); it, lab = [], []        # 十字架坐标系：y 沿腿
    sh = lambda y: T4(np.eye(3), (0, y, 0))
    def off(k, y):                                              # 爆炸位移
        if k == 'cross_u': return 0
        if k == 'link_c': return 95
        if k == 'tibia': return 215
        return -62 if y < 0 else 50 if y < 60 else 140 if y < 130 else 235
    for n, M, l in A.new:
        if l == L: it.append((*A.NT[n], sh(off(n, 0)) @ XI @ M, COL[n]))
    for i in A.inst:
        if A.leg_of(i) == L and i['k'] in hard:
            y = (XI @ i['m'] @ np.r_[A.VT[i['k']][0].mean(0), 1])[1]; it.append((*A.VT[i['k']], sh(off(i['k'], y)) @ XI @ i['m'], COL[i['k']]))
    for t, p in (('髋舵机', (-48, -92, 0)), ('十字U架', (-52, 6, 0)), ('股舵机', (-34, 92, 0)), ('侧C支架', (-34, 155, 0)), ('膝舵机', (-34, 226, 0)), ('小腿', (-34, 350, 0)), ('脚垫', (-28, 452, 0))): lab.append((t, p))
    render(it, os.path.join(d, '02_单腿爆炸图.png'), (-1, -.55, .9), (-1, 0, 0), size=(1900, 760), zoom=1.55, labels=lab)


if __name__ == '__main__':
    a = sys.argv[1:]
    if '--step' in a: i = a.index('--step'); STEP = a[i + 1]; del a[i:i + 2]
    A = Asm(STEP); bad = 0
    for k in a or ('fit', 'sweep', 'img'): print(f'== {dict(fit="静态装配", sweep="关节活动范围", img="出图")[k]}'); bad += bool({'fit': fit, 'sweep': sweep, 'img': img}[k](A))
    sys.exit(1 if bad else 0)
