# 用拓竹工作室命令行把塑料件按 X1C 分盘切片，直接得到能发给打印机的 .gcode.3mf，以及可以在拓竹工作室里打开修改的 .3mf 工程。
# 用法：python slice.py [盘名 ...]      先运行 libot.py 生成 stl/。拓竹工作室不在默认位置时设环境变量 BAMBU_STUDIO。
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, zipfile
import xml.etree.ElementTree as ET
import numpy as np
import trimesh
import libot

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, '..')
sys.path.insert(0, os.path.join(ROOT, '..', 'dock', 'cad'))
import plate as dock_plate      # 排版沿用对接接口的 Packer：避开左前角禁放区和前沿 13 mm 冲刷线带，整盘居中
STUDIO = os.environ.get('BAMBU_STUDIO') or next((p for p in (r'D:\Bambu Studio\bambu-studio.exe', r'C:\Program Files\Bambu Studio\bambu-studio.exe') if os.path.exists(p)), None)
MACHINE, PROCESS, FILAMENT = 'Bambu Lab X1 Carbon 0.4 nozzle', '0.20mm Standard @BBL X1C', 'Generic PETG'
# 全局设置：所有零件都一样，不用分零件设置。4 圈墙让 3 mm 左右的薄壁自动变成实心，厚的地方里面 15% 螺旋体
OVERRIDE = {'wall_loops': '4', 'top_shell_layers': '5', 'bottom_shell_layers': '4', 'sparse_infill_density': '15%', 'sparse_infill_pattern': 'gyroid',
            'enable_support': '0', 'curr_bed_type': 'Textured PEI Plate', 'brim_type': 'no_brim'}


def flatten(kind, name):
    """沿 inherits 展开系统预设"""
    d = os.path.join(os.path.dirname(STUDIO), 'resources', 'profiles', 'BBL', kind)
    c = json.load(open(os.path.join(d, name + '.json'), encoding='utf-8')); out = {}
    if c.get('inherits'): out = flatten(kind, c['inherits'])
    for inc in c.get('include', []): out.update({k: v for k, v in flatten(kind, inc).items() if k not in ('name', 'type', 'from', 'instantiation', 'setting_id')})
    out.update(c); return out


def presets(tmp, extra=None):
    m, p, f = flatten('machine', MACHINE), flatten('process', PROCESS), flatten('filament', FILAMENT); p.update(OVERRIDE); p.update(extra or {})
    fs = []
    for k, c in (('machine', m), ('process', p), ('filament', f)):
        for q in ('inherits', 'include', 'instantiation', 'description'): c.pop(q, None)
        c['from'] = 'system'; fn = os.path.join(tmp, k + '.json'); json.dump(c, open(fn, 'w', encoding='utf-8'), ensure_ascii=False); fs.append(fn)
    return fs



# 盘名: (文件名, [(零件, 数量)], 这一盘另外改的设置)。十字 U 架只有两条窄边贴床，加 5 mm 外侧 Brim 防倒
BRIM = {'brim_type': 'outer_only', 'brim_width': '5', 'brim_object_gap': '0.1'}
PLATES = {
    '0': ('第0盘_试装一条腿', [('cross_u', 1), ('link_c', 1), ('tibia', 1)], BRIM),
    '1': ('第1盘_机身板', [('body_top', 1), ('body_bottom', 1)], {}),
    '2': ('第2盘_十字U架和侧C支架', [('cross_u', 5), ('link_c', 5)], BRIM),
    '3': ('第3盘_小腿和对接垫柱', [('tibia', 5), ('dock_spacer', 4)], {}),
}

# 排版的零件间距、离平台左右后边的距离（mm）；要打 Brim 的盘间距放大，机身板直接给定位置
LAYOUT = {'0': (14.0, 6.0), '2': (14.0, 6.0)}
FIXED = {'1': [('body_bottom', 0, 65.5, 134.0), ('body_top', 0, 190.5, 134.0)]}     # 两块 120 × 160 的板并排正放：间距 5，离左右边 5.5


def studio(args, cwd):
    r = subprocess.run([STUDIO] + args, cwd=cwd, capture_output=True, timeout=300)
    if r.returncode: raise SystemExit(f'拓竹工作室返回 {r.returncode}\n' + (r.stdout + r.stderr).decode('utf-8', 'replace')[-1500:])


def layout(items, gap, edge):
    """每件的 (零件名, 转角, x, y)：x、y 是打印朝向 STL 原点在平台上的位置"""
    sil = {p: dock_plate.outline(dock_plate.projection(trimesh.load(os.path.join(ROOT, 'stl', p + '.stl')))) for p, _ in items}
    pk = dock_plate.Packer(sil, gap); pr = dict(dock_plate.PRINTERS['x1c'], edge=edge); dock_plate.NAMES.update({k: v[2] for k, v in libot.PARTS.items()})
    placed = pk.fit([p for p, n in items for _ in range(n)], pr); return placed


def rezip(src, dst, edit):
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as b:
        for n in a.namelist():
            d = a.read(n); d = edit(n, d)
            if d is not None: b.writestr(n, d)


def check(f):
    """复核：零件都在平台内、离前沿 ≥ 13 mm 的冲刷线带和左前角禁放区不相碰、互不重叠；返回 (秒, 克, 警告)"""
    z = zipfile.ZipFile(f); t = z.read('Metadata/slice_info.config').decode(); g = lambda k: re.search(rf'key="{k}" value="([^"]*)"', t).group(1)
    j = json.loads(z.read('Metadata/plate_1.json')); bb = [(o['name'], o['bbox']) for o in j['bbox_objects']]
    for n, (x0, y0, x1, y1) in bb:
        assert x0 >= 0 and y0 >= 0 and x1 <= 256 and y1 <= 256, (n, '超出平台')
        assert not (x0 < 18 and y0 < 28), (n, '压到左前角禁放区')
        assert y0 >= 12.5, (n, '压到前沿冲刷线带')
    code = z.read('Metadata/plate_1.gcode').decode('utf-8', 'replace')
    assert hashlib.md5(z.read('Metadata/plate_1.gcode')).hexdigest().upper() == z.read('Metadata/plate_1.gcode.md5').decode().strip().upper(), 'gcode 校验和不对'
    return int(g('prediction')), float(g('weight')), re.findall(r'<warning [^>]*>', t), bb, code


def make(key):
    name, items, extra = PLATES[key]; tmp = tempfile.mkdtemp(prefix='libot_'); out = os.path.join(ROOT, 'print'); os.makedirs(out, exist_ok=True)
    fs = presets(tmp, extra); stl = []
    for p, n in items:
        for i in range(n):
            q = f'{p}_{i + 1}.stl' if n > 1 else f'{p}.stl'; shutil.copy(os.path.join(ROOT, 'stl', p + '.stl'), os.path.join(tmp, q)); stl.append(q)
    base = ['--load-settings', f'{fs[0]};{fs[1]}', '--load-filaments', fs[2], '--orient', '0', '--outputdir', tmp]
    studio(base + ['--arrange', '1', '--export-3mf', 'raw.3mf'] + stl, tmp)            # 先出工程，再把每件挪到自己排的位置
    placed = [dict(key=k, ang=a, tx=x, ty=y) for k, a, x, y in FIXED[key]] if key in FIXED else layout(items, *LAYOUT.get(key, (8.0, 6.0))); pool = {}
    for q in placed: pool.setdefault(q['key'], []).append(q)
    with zipfile.ZipFile(os.path.join(tmp, 'raw.3mf')) as z: cfg, mdl = z.read('Metadata/model_settings.config').decode(), z.read('3D/3dmodel.model').decode()
    names = {o.get('id'): next(m.get('value') for m in o if m.get('key') == 'name') for o in ET.fromstring(cfg).iter('object')}

    def move(m):
        oid = re.search(r'objectid="(\d+)"', m.group(0)).group(1); p = re.sub(r'(_\d+)?\.stl$', '', names[oid]); q = pool[p].pop(0)
        T = [float(v) for v in re.search(r'transform="([^"]*)"', m.group(0)).group(1).split()]; c, s = np.cos(np.radians(q['ang'])), np.sin(np.radians(q['ang']))
        ctr = q['ctr'] = centers[p]; x = q['tx'] + c * ctr[0] - s * ctr[1]; y = q['ty'] + s * ctr[0] + c * ctr[1]
        return re.sub(r'transform="[^"]*"', 'transform="' + ' '.join(f'{v:.6g}' for v in (c, s, 0, -s, c, 0, 0, 0, 1, x, y, T[11])) + '"', m.group(0))
    centers = {}
    for p, _ in items: bd = trimesh.load(os.path.join(ROOT, 'stl', p + '.stl')).bounds; centers[p] = (bd[0] + bd[1])[:2] / 2     # 拓竹把每件的原点移到包围盒中心
    new = re.sub(r'<item [^>]*/>', move, mdl); assert not any(pool.values())
    rezip(os.path.join(tmp, 'raw.3mf'), os.path.join(tmp, 'placed.3mf'), lambda n, d: new.encode() if n == '3D/3dmodel.model' else d)
    studio(['--arrange', '0', '--orient', '0', '--slice', '0', '--outputdir', tmp, '--export-3mf', 'out.3mf', os.path.join(tmp, 'placed.3mf')], tmp)
    # 命令行导出的切片文件里打印机型号是空的，补成和图形界面导出的一样（X1C = BL-P001）
    fix = lambda n, d: d.replace(b'key="printer_model_id" value=""', b'key="printer_model_id" value="BL-P001"') if n == 'Metadata/slice_info.config' else d
    g = os.path.join(out, name + '.gcode.3mf'); rezip(os.path.join(tmp, 'out.3mf'), g, fix)
    # 工程文件：去掉 gcode，在拓竹工作室里打开可以改设置、换耗材再切
    rezip(os.path.join(tmp, 'out.3mf'), os.path.join(out, name + '.3mf'), lambda n, d: None if '.gcode' in n or n == 'Metadata/slice_info.config' else re.sub(rb'\s*<metadata key="gcode_file" value="[^"]*"/>', b'', d) if n == 'Metadata/model_settings.config' else d)
    sec, w, warn, bb, code = check(g); shutil.rmtree(tmp, ignore_errors=True)
    print(f'{name}：{sum(n for _, n in items)} 件，{w:.0f} g，{sec // 3600} 小时 {sec % 3600 // 60} 分，警告 {warn or "无"}', flush=True)
    for n, b in bb: print(f'   {n:18s} x {b[0]:6.1f}~{b[2]:6.1f}  y {b[1]:6.1f}~{b[3]:6.1f}')
    return sec, w


if __name__ == '__main__':
    for k in sys.argv[1:] or PLATES: make(k)
