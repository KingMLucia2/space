// UDI-1 预览图渲染：本地起 HTTP 服务（根目录 = 仓库根），无头 Chromium 打开 dock/cad/viewer.html，逐张截图到 dock/img/。
// 先运行 udi1.py 和 frames.py 生成 dock/build/；three.js 用 promo/node_modules（在 promo/ 下 npm install）。
// 用法：node render.mjs [--only 01,03] [--dsf 2]
import { createRequire } from 'module';
import http from 'http'; import fs from 'fs'; import path from 'path';
const require = createRequire(import.meta.url);
let chromium;   // 先找项目或全局安装的 playwright，找不到再用云端环境预装的那份
try { ({ chromium } = require('playwright')); } catch { ({ chromium } = require('/opt/node-tools/node_modules/playwright')); }
const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), '../..');
const args = Object.fromEntries(process.argv.slice(2).join(' ').split('--').filter(Boolean).map((a) => { const [k, ...v] = a.trim().split(/\s+/); return [k, v.join(' ') || true]; }));
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.stl': 'application/octet-stream' };
const server = http.createServer((req, res) => {
  const f = path.join(root, decodeURIComponent(req.url.split('?')[0]));
  if (!f.startsWith(root) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'Content-Type': types[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(res);
}).listen(0);

const D2R = Math.PI / 180;
const BOLT_AZ = [0, 120, 240];
const pol = (r, az, z) => [r * Math.cos(az * D2R), r * Math.sin(az * D2R), z];
const cam = (az, el, dist, target, fov = 26) => ({ type: 'persp', fov, target, pos: [target[0] + dist * Math.cos(el * D2R) * Math.cos(az * D2R), target[1] + dist * Math.cos(el * D2R) * Math.sin(az * D2R), target[2] + dist * Math.sin(el * D2R)] });
const PASSIVE = ['passive_base', 'passive_head', 'm6'];

// 剖面视图（y = 0 平面剖开，从 −y 方向正视）
const secCam = (h = 150, tx = 22, tz = 20) => ({ type: 'ortho', height: h, target: [tx, 0, tz], pos: [tx, -600, tz], up: [0, 0, 1] });
const SEC_CLIP = [{ n: [0, 1, 0], c: 0 }];

const views = {
  '01_总览': {
    w: 1400, h: 900, title: '通用对接接口 UDI-1：接近与捕获前',
    caption: '上：无人机端（主动端，锁定机构全部在这一侧）　下：六足机器人端（被动端，没有任何运动件和电子件）',
    sets: [{ dir: 'build/ready' }, { dir: 'build/locked', only: PASSIVE, offset: [0, 0, -96] }],
    cam: cam(-30, -19, 700, [6, 6, -2], 24), groundZ: -106.5,
    labels: [
      { text: '导向喇叭<small>45° 内锥，捕获范围 ±42 mm</small>', at: pol(64, -70, 1), d: [-170, 40] },
      { text: '舵机舱<small>RDS3218 舵机经 24:64 齿轮驱动凸轮环</small>', at: pol(80, 72, 40), d: [150, -50] },
      { text: '顶板<small>4×M4 接无人机机腹</small>', at: pol(60, -40, 71), d: [-160, -60] },
      { text: '蘑菇头<small>下表面 15° 锥面</small>', at: [0, -12, -96 + 58], d: [-210, 0] },
      { text: '防转键<small>进入喇叭口缺口，偏航 ±7° 自动对正</small>', at: pol(64, 0, -96 + 7), d: [150, 30] },
      { text: '定心锥唇<small>与喇叭内壁贴合，承担横向力</small>', at: pol(57.5, -95, -96 + 2), d: [-190, 60] },
      { text: '被动端底板<small>4×M4（Ø92）接六足机器人</small>', at: pol(70, -60, -96 - 5), d: [180, 40] },
    ],
  },
  '02_锁定剖切': {
    w: 1400, h: 900, title: '锁定状态（1/4 剖切）',
    caption: '三个锁舌卡在蘑菇头下方，凸轮环转到锁定位后锁舌不能后退；载荷经锁舌 → 滑槽底面 → 壳体 → 顶板传到无人机',
    sets: [{ dir: 'build/locked' }], clip: [{ n: [-1, 0, 0], c: 0 }, { n: [0, 1, 0], c: 0 }], clipIntersection: true,
    cam: cam(-52, 24, 470, [6, -2, 32], 24),
    labels: [
      { text: '锁舌 ×3<small>弹簧推出，斜面被顶开</small>', at: [24, 0, 49.5], d: [170, -170] },
      { text: '拨销<small>M3×18 不锈钢圆头销</small>', at: [30, 0, 55], d: [250, -90] },
      { text: '凸轮环<small>锁定 / 就绪 / 打开三工位</small>', at: [40, 0, 60.5], d: [150, -230] },
      { text: '压簧', at: [47, 0, 47], d: [260, -10] },
      { text: '蘑菇头<small>15° 锥面与锁舌顶面贴合</small>', at: [0, -12, 56], d: [-250, -150] },
      { text: 'M6 钢螺栓贯穿<small>塑料件只受压，拉力由钢件承担</small>', at: [0, 0, 26], d: [-270, -20] },
      { text: '喇叭口下沿压在底板上<small>轴向承压面</small>', at: [64, 0, 0], d: [220, 120] },
      { text: '定心锥唇<small>横向力直接传给喇叭</small>', at: [57.5, 0, 1.5], d: [60, 190] },
      { text: '防转键', at: [64, 0, 6], d: [270, 50] },
    ],
  },
  '03_爆炸图': {
    w: 1500, h: 1000, title: '零件爆炸图（打印件 7 种 9 件 + 标准件）',
    caption: '左：无人机端　右：六足机器人端　白色/黑色/橙色为 3D 打印件，银色为钢件',
    sets: [
      { dir: 'build/locked', hide: PASSIVE, offset: [0, 0, 0], explode: Object.assign({ top_plate: [0, 0, 178], servo: [22, 38, 104], servo_case: [22, 38, 104], cable: [22, 38, 104], horn: [22, 38, 122], pinion: [22, 38, 140], cam_ring: [0, 0, 96] },
        ...BOLT_AZ.map((az, i) => ({ [`latch_bolt_${i}`]: pol(22, az, 52), [`spring_${i}`]: pol(22, az, 52), [`pin_${i}`]: pol(22, az, 72) }))) },
      { dir: 'build/locked', only: PASSIVE, offset: [215, 150, -40], explode: { passive_head: [0, 0, 32], m6: [0, 0, 98] } },
    ],
    cam: cam(-62, 20, 1120, [80, 70, 80], 26), ground: false,
    labels: [
      { text: '顶板', at: pol(66, -110, 178 + 66), d: [-120, -30] },
      { text: '舵机 RDS3218<small>双轴，出线在输出轴一端</small>', at: [24 + 22, 50 + 38, 104 + 40], d: [170, 10] },
      { text: '舵盘 Ø20<small>4×M3 螺丝接小齿轮</small>', at: [33 + 22 + 10, 57 + 38, 122 + 56], d: [200, -10] },
      { text: '小齿轮 24 齿', at: [33 + 22, 57 + 38, 140 + 60], d: [150, -40] },
      { text: '凸轮环（扇形齿 m1.5）', at: pol(45, -120, 96 + 61), d: [-170, 20] },
      { text: '锁舌 ×3 + 压簧 + 拨销', at: pol(46, -120, 52 + 50), d: [-180, 40] },
      { text: '壳体（导向喇叭）', at: pol(66, -110, 10), d: [-150, 40] },
      { text: 'M6×65 内六角螺栓', at: [215, 150, -40 + 98 + 30], d: [130, -30] },
      { text: '蘑菇头', at: [215, 150, -40 + 32 + 58], d: [140, 0] },
      { text: '被动端底板', at: pol(70, -40, 0).map((v, i) => v + [215, 150, -45][i]), d: [130, 40] },
    ],
  },
  '04_剖面三工位': {
    w: 1500, h: 820, title: '剖面：凸轮环三个工位',
    caption: '沿锁舌中心剖开。橙色凸轮环只控制锁舌的“可退范围”，锁舌本身由弹簧推出',
    panels: [
      { rect: [0, 80, 500, 740], ptitle: '① 锁定', sets: [{ dir: 'build/locked', hide: ['cable'] }], clip: SEC_CLIP, cam: secCam(150, 20, 16), ground: false,
        psub: '凸轮环 2°：锁舌被挡住、不能后退<br>蘑菇头被 15° 锥面拉紧，底板压紧喇叭口' },
      { rect: [500, 80, 500, 740], ptitle: '② 就绪（等待捕获）', sets: [{ dir: 'build/ready', hide: ['cable'] }], clip: SEC_CLIP, cam: secCam(150, 20, 16), ground: false,
        psub: '凸轮环 19°：锁舌伸出，可以被顶开<br>蘑菇头顶上来时自动卡住（像门锁斜舌）' },
      { rect: [1000, 80, 500, 740], ptitle: '③ 打开（分离）', sets: [{ dir: 'build/open', hide: ['cable'] }], clip: SEC_CLIP, cam: secCam(150, 20, 16), ground: false,
        psub: '凸轮环 44°：拨销被凸轮槽拉回<br>锁舌缩进壳体，被动端自由脱开' },
    ],
  },
  '05_捕获过程': {
    w: 1900, h: 780, title: '捕获过程：不需要通电，弹簧锁舌自动卡住',
    caption: '无人机就绪工位下降（图中以无人机为参照，被动端相对上升），最后由舵机把凸轮环转到锁定',
    panels: [0, 1, 2, 3, 4].map((i) => ({
      rect: [i * 380, 80, 380, 700], sets: [{ dir: `build/capture_${i}`, hide: ['cable'] }], clip: SEC_CLIP, cam: secCam(150, 20, 16), ground: false,
      ptitle: ['① 接近', '② 锥面顶开锁舌', '③ 最大直径通过', '④ 弹簧推回、锥面拉紧', '⑤ 转到锁定'][i],
      psub: ['相对高度 −26 mm<br>锁舌全伸出（鼻尖 r 11.5）', '−13 mm<br>45° 导入锥推锁舌外退', '−5 mm<br>锁舌退到 r 18，贴着圆柱段', '−0.6 mm<br>锁舌进到蘑菇头下方', '0 mm（贴合）<br>凸轮环 19° → 2°，锁舌被挡住'][i],
    })),
  },
  '06_机构俯视': {
    w: 1400, h: 900, title: '机构俯视（拆掉顶板）',
    caption: '舵机经 24:64 齿轮带动凸轮环转动；三根拨销穿过壳体上的径向槽，插在凸轮环的成形槽里',
    sets: [{ dir: 'build/locked', hide: ['top_plate', ...PASSIVE] }],
    cam: { type: 'ortho', height: 205, target: [12, 22, 40], pos: [12, 22, 600], up: [0, 1, 0] }, ground: false,
    labels: [
      { text: '凸轮环（锁定位 2°）', at: pol(42, 200, 61.3), d: [-150, -40] },
      { text: '拨销（M3×18 圆头销）', at: pol(30, 240, 61.3), d: [-170, 40] },
      { text: '凸轮槽', at: pol(33, 105, 61.3), d: [-120, -90] },
      { text: '小齿轮 24 齿', at: [33, 57, 61], d: [150, -40] },
      { text: '扇形齿 m1.5', at: pol(48, 20, 61), d: [170, 20] },
      { text: '舵机舱', at: [-4, 80, 61], d: [-150, -20] },
      { text: '舵机线<small>沿内侧缝走，从顶板走线孔出去</small>', at: [8, 58, 61], d: [-390, -62] },
      { text: '顶板螺柱（M3 热熔螺母）', at: pol(58, 300, 61.6), d: [150, 40] },
      { text: '喉部（蘑菇头从这里进入）', at: [0, 0, 61], d: [-10, 200] },
    ],
  },
};

const only = args.only && args.only !== true ? String(args.only).split(',') : null;
const dsf = +(args.dsf || 2);
const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
const outDir = path.join(root, 'dock/img');
fs.mkdirSync(outDir, { recursive: true });
for (const [name, spec] of Object.entries(views)) {
  if (only && !only.some((o) => name.startsWith(o))) continue;
  const t0 = Date.now();
  const page = await browser.newPage({ viewport: { width: spec.w, height: spec.h }, deviceScaleFactor: dsf });
  page.on('pageerror', (e) => console.log('[pageerror]', e.message));
  page.on('console', (m) => { if (m.type() === 'error') console.log('[page]', m.text().slice(0, 300)); });
  await page.goto(`http://localhost:${server.address().port}/dock/cad/viewer.html`);
  await page.waitForFunction('window.ready === true', null, { timeout: 60000 });
  await page.evaluate((s) => window.show(s), spec);
  const out = path.join(outDir, `${name}.png`);
  fs.writeFileSync(out, await page.screenshot({ type: 'png' }));
  await page.close();
  console.log(name, `${((Date.now() - t0) / 1000).toFixed(1)} s`);
}
await browser.close(); server.close();
