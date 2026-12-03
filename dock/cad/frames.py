# 导出预览渲染用的“捕获过程”各帧零件（世界坐标 STL）到 dock/build/capture_*/
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cadquery as cq
import udi1, check

FRAMES = [  # (被动端相对锁定位置的高度 mm, 凸轮环工位)
    (-26.0, 'ready'), (-13.0, 'ready'), (-5.0, 'ready'), (-0.6, 'ready'), (0.0, 'locked'),
]


def main(outdir):
    P = udi1.P
    parts = udi1.build_parts()
    info = []
    for i, (dz, mode) in enumerate(FRAMES):
        n, _ = check.nose_actual(parts, dz)
        th = P['th_ready'] if mode == 'ready' else P['th_lock']
        udi1.STATES['_f'] = dict(th=th, nose=n, peg_dz=dz)
        d = os.path.join(outdir, 'build', f'capture_{i}')
        os.makedirs(d, exist_ok=True)
        manifest = {}
        for name, shape in udi1.placed(parts, '_f').items():
            cq.exporters.export(shape, os.path.join(d, f'{name}.stl'), tolerance=0.03, angularTolerance=0.15)
            manifest[name] = udi1.color_key(name)
        with open(os.path.join(d, 'manifest.json'), 'w') as f:
            json.dump(manifest, f)
        info.append(dict(dz=dz, mode=mode, nose=round(n, 2), pin_r=round(n + P['pin_s'], 2)))
        print(info[-1])
    with open(os.path.join(outdir, 'build', 'capture.json'), 'w') as f:
        json.dump(info, f)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
