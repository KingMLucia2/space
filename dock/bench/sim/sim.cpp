// 台架程序逻辑仿真：舵机 + 凸轮环模型（两头在 −1° 和 47° 挡住）+ 模拟操作员
// 用法：bash run.sh（编译并跑全部场景）；单跑：build/sim <场景> <舵机行程°> <转向 ±1> <1500 µs 时的环转角> [EEPROM 文件]
#include "Arduino.h"
#include "Servo.h"
#include "EEPROM.h"
#include <cmath>
#include <utility>

uint64_t g_us = 0;
SerialMock Serial;
uint8_t g_eeprom[1024];

#include "../udi1_bench/udi1_bench.ino"

static double nowms() { return g_us / 1000.0; }
struct World {
  double usPerDeg = 2000.0 / 180;
  int dir = 1;
  double thMid = 23;
  double sa = 0;  // 舵机实际角度（相对 1500 µs）
  int pulse = 1500;
  bool att = false;
  int firstPulse = -1;
  double lastPulseT = 0;
  bool head = false;
  int key[3] = {1, 1, 1};
  int led = 0;
  std::string rx;
  std::vector<std::pair<uint64_t, std::string>> inq;
  bool calDone = false;
  double cmdMin = 1e9, cmdMax = -1e9;
  double stallMs = 0;
} W;

double saOfTh(double th) { return (th - W.thMid) / (W.dir * 24.0 / 64.0); }
double thOfSa(double sa) { return W.thMid + W.dir * sa * 24.0 / 64.0; }
double cmdTh() { return thOfSa((W.pulse - 1500) / W.usPerDeg); }
double ringTh() { return thOfSa(W.sa); }
bool stalled() { double c = cmdTh(); return W.att && (c < -1.01 || c > 47.01); }
double clampedTarget() {
  double t = (W.pulse - 1500) / W.usPerDeg, lo = saOfTh(-1), hi = saOfTh(47);
  if (lo > hi) std::swap(lo, hi);
  return t < lo ? lo : (t > hi ? hi : t);
}

void sim_servo(int us, bool attached) {
  if (attached && !W.att && W.firstPulse < 0) W.firstPulse = us;
  if (us != W.pulse || attached != W.att) W.lastPulseT = nowms();
  W.pulse = us;
  W.att = attached;
}

std::function<void()> g_user;
static uint64_t lastUserUs = 0;
void sim_advance(uint64_t dus) {
  uint64_t end = g_us + dus;
  while (g_us < end) {
    uint64_t step = end - g_us;
    if (step > 1000) step = 1000;
    g_us += step;
    if (W.att) {
      double tgt = clampedTarget(), mv = 375.0 * step / 1e6;  // DS3218 约 0.16 s/60°
      W.sa = W.sa < tgt ? (W.sa + mv > tgt ? tgt : W.sa + mv) : (W.sa - mv < tgt ? tgt : W.sa - mv);
    }
    if (W.calDone && W.att) {
      double c = cmdTh();
      if (c < W.cmdMin) W.cmdMin = c;
      if (c > W.cmdMax) W.cmdMax = c;
      if (stalled()) W.stallMs += step / 1000.0;
    }
    for (auto it = W.inq.begin(); it != W.inq.end();) {
      if (it->first <= g_us) { W.rx += it->second; it = W.inq.erase(it); } else ++it;
    }
    if (g_us - lastUserUs >= 1000) { lastUserUs = g_us; if (g_user) g_user(); }
  }
}
int SerialMock::available() { sim_advance(5); return (int)W.rx.size(); }
int SerialMock::read() { if (W.rx.empty()) return -1; int c = (unsigned char)W.rx[0]; W.rx.erase(0, 1); return c; }
static bool lineStart = true;
void SerialMock::put(const std::string &s) {
  out += s;
  for (char c : s) {
    if (lineStart) { printf("[%8.3f] ", nowms() / 1000); lineStart = false; }
    putchar(c);
    if (c == '\n') lineStart = true;
  }
}
void pinMode(uint8_t, uint8_t) {}
void digitalWrite(uint8_t p, uint8_t v) { if (p == 13) W.led = v; }
int digitalRead(uint8_t p) {
  sim_advance(5);
  if (p >= 2 && p <= 4) return W.key[p - 2];
  if (p == 5) return W.head ? LOW : HIGH;
  return HIGH;
}

// ---------------- 操作员脚本 ----------------
struct Step { std::function<bool()> cond; std::function<bool()> act; };
std::vector<Step> ST;
size_t si = 0, mark = 0;
double stepT = 0;
void runSteps() {
  if (si < ST.size() && ST[si].cond() && ST[si].act()) { si++; stepT = nowms(); mark = Serial.out.size(); }
}
bool settled() { return W.inq.empty() && W.rx.empty() && fabs(W.sa - clampedTarget()) < 1e-9 && nowms() - W.lastPulseT > 100; }
bool outSince(const char *s) { return Serial.out.find(s, mark) != std::string::npos; }
void send(const std::string &s) { W.inq.push_back({g_us + 1000, s}); printf("            >>> %s", s.c_str()); if (s.back() != '\n') printf("\n"); }
void cmd(const std::string &s, double wait = 150) { ST.push_back({[=] { return settled() && nowms() - stepT >= wait; }, [=] { send(s + "\n"); return true; }}); }
void waitOut(const char *s) { ST.push_back({[=] { return outSince(s); }, [] { return true; }}); }
void userWait(double ms) { ST.push_back({[=] { return nowms() - stepT >= ms; }, [] { return true; }}); }
void waitSettled() { ST.push_back({[] { return settled() && nowms() - stepT >= 150; }, [] { return true; }}); }
void doIt(std::function<void()> f) { ST.push_back({[] { return true; }, [=] { f(); return true; }}); }

int fails = 0;
void check(const char *name, bool ok, const std::string &detail = "") {
  printf("%s %s %s\n", ok ? "  [通过]" : "  [失败]", name, detail.c_str());
  if (!ok) fails++;
}
std::string fmt(const char *f, double a, double b = 0, double c = 0) { char buf[200]; snprintf(buf, 200, f, a, b, c); return buf; }

bool limitHit = false;
// 操作员往一头转，看到凸轮环停住、舵机顶住就输入 L / O
void seekEnd(bool open) {
  ST.push_back({[] { return settled() && nowms() - stepT >= 150; }, [=] {
    if (outSince("极限")) { limitHit = true; return true; }
    if (stalled()) { send(open ? "O\n" : "L\n"); return true; }
    double rem = open ? 47 - ringTh() : ringTh() + 1;
    char sgn = ((open ? 1 : -1) * W.dir > 0) ? '+' : '-';
    send(rem > 4 ? std::string(1, sgn) + "50\n" : std::string(1, sgn) + "\n");
    stepT = nowms();
    return false;
  }});
}

double thL, thR, thO;
void calibrateAndVerify() {
  ST.push_back({[] { return nowms() > 300 && settled(); }, [] { check("上电第一个脉冲 = 1500 µs", W.firstPulse == 1500, fmt("(%.0f)", W.firstPulse)); return true; }});
  cmd("l");
  waitOut("要先标定");
  seekEnd(true);
  ST.push_back({[] { return limitHit || outSince("已退回到"); }, [] { return true; }});
  seekEnd(false);
  ST.push_back({[] { return limitHit || outSince("标定完成"); }, [] { W.calDone = !limitHit; return true; }});
}
void verifyStations() {
  cmd("l"); waitSettled(); doIt([] { thL = ringTh(); check("锁定 θ 在锁定段 [-1,4] 内且离两头 ≥0.5°", thL >= -0.5 && thL <= 3.5, fmt("θ=%.2f°", thL)); check("锁定时 LED 亮", W.led == 1); });
  cmd("r"); waitSettled(); doIt([] { thR = ringTh(); check("就绪 θ 在就绪段 [14,24] 内", thR >= 14.5 && thR <= 23.5, fmt("θ=%.2f°", thR)); check("就绪时 LED 灭", W.led == 0); });
  cmd("o"); waitSettled(); doIt([] { thO = ringTh(); check("打开 θ 在打开段 [42,47] 内且离尽头 ≥0.5°", thO >= 42.5 && thO <= 46.5, fmt("θ=%.2f°", thO)); });
  cmd("500"); waitSettled(); cmd("2500"); waitSettled(); cmd("+1000"); waitSettled(); cmd("-3000"); waitSettled();
  doIt([] { check("标定后任何指令都没顶到尽头", W.stallMs == 0 && W.cmdMin > -1 && W.cmdMax < 47, fmt("指令环转角范围 %.2f ~ %.2f°，顶住 %.0f ms", W.cmdMin, W.cmdMax, W.stallMs)); });
  cmd("L"); waitOut("已经标定过了");
}

int main(int argc, char **argv) {
  if (argc < 5) return 2;
  std::string sc = argv[1];
  W.usPerDeg = 2000.0 / atof(argv[2]);
  W.dir = atoi(argv[3]);
  W.thMid = atof(argv[4]);
  const char *eep = argc > 5 ? argv[5] : nullptr;
  memset(g_eeprom, 0xFF, sizeof g_eeprom);
  if (eep) { FILE *f = fopen(eep, "rb"); if (f) { if (fread(g_eeprom, 1, sizeof g_eeprom, f)) {} fclose(f); } }
  printf("== 场景 %s：%s° 舵机，转向 %+d，1500 µs 时环转角 %.1f° ==\n", sc.c_str(), argv[2], W.dir, W.thMid);
  printf("   真实两头：锁定一侧 %.0f µs，打开一侧 %.0f µs\n", 1500 + saOfTh(-1) * W.usPerDeg, 1500 + saOfTh(47) * W.usPerDeg);

  if (sc == "cal") {
    calibrateAndVerify();
    ST.push_back({[] { return true; }, [] { check("没有碰到 500/2500 µs 极限", !limitHit); return true; }});
    verifyStations();
  } else if (sc == "limit") {          // 小齿轮装偏，够不到一头
    seekEnd(true);
    ST.push_back({[] { return limitHit; }, [] { check("够不到尽头时提示小齿轮装偏", Serial.out.find("小齿轮装偏") != std::string::npos); return true; }});
  } else if (sc == "boot") {           // 已标定：上电直接到锁定
    ST.push_back({[] { return nowms() > 300 && settled(); }, [] {
      check("已标定时上电第一个脉冲 = 锁定", W.firstPulse == posUs[P_LOCK], fmt("(%.0f vs 锁定 %.0f)", W.firstPulse, posUs[P_LOCK]));
      check("上电锁定时环在锁定段", ringTh() >= -0.5 && ringTh() <= 3.5, fmt("θ=%.2f°", ringTh())); return true; }});
  } else if (sc == "typing") {         // 逐字发送（不带行结尾），标定前
    ST.push_back({[] { return nowms() > 300; }, [] { return true; }});
    for (const char *c : {"1", "5", "0", "0"}) { ST.push_back({[] { return nowms() - stepT >= 200; }, [=] { send(c); return true; }}); }
    userWait(500);
    doIt([] { check("逐字输入的数字都被拒绝，舵机没动", W.pulse == 1500 && Serial.out.find("脉宽要在") != std::string::npos, fmt("(脉宽 %.0f)", W.pulse)); });
    cmd("+"); waitSettled(); doIt([] { check("+ 走 10 µs", W.pulse == 1510); });
    cmd("+++"); waitSettled(); doIt([] { check("+++ 走 30 µs", W.pulse == 1540); });
    cmd("-40"); waitSettled(); doIt([] { check("-40 走 40 µs", W.pulse == 1500); });
    cmd("1400"); waitSettled(); cmd("L"); waitSettled(); cmd("1600"); waitSettled(); cmd("O");
    waitOut("已作废");
    doIt([] { check("两头太近时作废", !calibrated() && cfg.saved == 0); });
  } else if (sc == "loops") {          // 需要先在同一 EEPROM 里标定过
    ST.push_back({[] { return nowms() > 300 && settled(); }, [] { return true; }});
    cmd("s"); cmd("c3"); waitOut("已完成 3 次");
    waitSettled(); doIt([] { check("c3 结束停在锁定", atPos == P_LOCK && ringTh() < 4); });
    cmd("c50"); userWait(2500); doIt([] { send("q"); }); waitOut("已中止");
    userWait(300); doIt([] { check("串口字符中止后没有多执行命令", Serial.out.find("不认识", mark) == std::string::npos); });
    cmd("c50"); userWait(2000);
    doIt([] { W.key[2] = 0; }); userWait(300); doIt([] { W.key[2] = 1; }); userWait(500);
    doIt([] { check("按键中止循环", Serial.out.find("已中止") != std::string::npos);
              size_t p = Serial.out.rfind("已中止");
              check("中止用的按键松开后没再触发“打开”", Serial.out.find("→", p) == std::string::npos); });
    // 自动锁定
    cmd("r"); waitSettled(); cmd("a"); waitSettled();
    doIt([] { W.head = true; }); userWait(3); doIt([] { W.head = false; }); userWait(4); doIt([] { W.head = true; });   // 开关抖动
    userWait(1000);
    doIt([] { check("就绪时蘑菇头到位 → 自动锁定", atPos == P_LOCK && Serial.out.find("自动锁定（第 1 次）") != std::string::npos); });
    cmd("o"); waitSettled(); cmd("r"); userWait(1500);
    doIt([] { check("蘑菇头一直在、转回就绪时不会马上又锁", atPos == P_READY); });
    doIt([] { W.head = false; }); userWait(500);
    doIt([] { W.head = true; }); userWait(100); doIt([] { W.head = false; }); userWait(800);
    doIt([] { check("只顶到 0.1 秒（不到 0.15 秒）不锁", atPos == P_READY); });
    doIt([] { W.head = true; }); userWait(800);
    doIt([] { check("重新顶到位 → 自动锁定第 2 次", atPos == P_LOCK && captures == 2); });
    cmd("a"); cmd("o"); waitSettled(); doIt([] { W.head = false; }); userWait(1200);
    // 捕获循环
    cmd("t");
    ST.push_back({[] { return true; }, [] {
      static double lastT = 0;
      double th = ringTh();
      if (settled() && nowms() - lastT > 300) {
        if (th > 14 && th < 24 && !W.head) { W.head = true; lastT = nowms(); }
        else if (th > 42 && W.head) { W.head = false; lastT = nowms(); }
      }
      return outSince("第 5 次");
    }});
    userWait(200); doIt([] { send("q\n"); }); waitOut("次捕获");
    doIt([] { check("捕获循环计数 5 次", Serial.out.find("完成 5 次捕获") != std::string::npos); });
    cmd("x"); userWait(300); doIt([] { check("x 停止输出", !W.att); });
    cmd("r"); waitSettled(); doIt([] { check("x 之后再发命令恢复输出", W.att && atPos == P_READY); });
    cmd("!"); waitSettled(); cmd("l"); waitOut("要先标定");
    doIt([] { check("清除标定后 l 被拒绝", true); });
  }
  doIt([] {});
  g_user = runSteps;
  setup();
  while (si < ST.size() && nowms() < 600000) loop();
  if (si < ST.size()) check("脚本走完", false, fmt("停在第 %.0f 步", si));
  if (eep) { FILE *f = fopen(eep, "wb"); fwrite(g_eeprom, 1, sizeof g_eeprom, f); fclose(f); }
  printf("== %s：%d 项失败 ==\n", sc.c_str(), fails);
  return fails ? 1 : 0;
}
