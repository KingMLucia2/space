// UDI-1 台架测试程序：不装无人机，用单片机操作对接接口的舵机，并标定锁定、就绪、打开三个工位。
// 板子：Arduino Uno / Nano（Mega 也行），或者 STM32F103C8T6 最小系统板（Blue Pill）。
//   只用 Arduino IDE 自带的 Servo、EEPROM 库；STM32 要装 STM32duino 支持包（dock/README.md 第 10.2 节）。
//   STM32F103C8T6 也可以不装 Arduino IDE，直接烧 dock/bench/firmware/ 里编译好的固件。
//   STM32 版的标定存在闪存 0x0800FC00（64 KB 芯片的最后一页），由同一文件夹的 build_opt.h 指定。
//
// 接线（Arduino / STM32F103C8T6）
//   舵机信号线（黄/白）       → D9 / PA8
//   舵机电源（红 +、黑/棕 −） → 外接 6.0 V 电源（可调稳压电源，或 6 V 降压模块）
//                               不要接板子的 5V 脚：电流不够，板子会复位
//   外接电源负极              → 板子 GND（必须共地）
//   按键（可选）              → 锁定 D2 / PB12、就绪 D3 / PB13、打开 D4 / PB14，按键另一端接 GND
//   到位开关（可选）          → 微动开关 COM 接 GND、NO 接 D5 / PB15；蘑菇头顶到开关时为低电平
//   串口（只有 STM32 要接）   → USB 转串口模块（CH340 等）：TXD 接 PA10、RXD 接 PA9、GND 接 GND
//
// 用法：串口监视器选 115200 波特，输入 h 看命令。第一次用要先标定（dock/README.md 第 10.3 节）。
// 标定以前只能用 + / - 或直接输入脉宽来转，l、o 不能用：舵机转向和小齿轮装的位置都还不知道，
// 直接转过去可能把拨销顶在凸轮槽尽头，塑料齿轮会崩齿。

#include <Servo.h>
#include <EEPROM.h>

#if defined(ARDUINO_ARCH_STM32)
// STM32F103C8T6 最小系统板（Blue Pill）。串口用 USART1（PA9 发、PA10 收），接 USB 转串口模块
const uint8_t PIN_SERVO = PA8;
const uint8_t PIN_KEY[3] = {PB12, PB13, PB14};  // 锁定、就绪、打开
const uint8_t PIN_HEAD = PB15;                  // 到位开关
const uint8_t LED_LIT = LOW;                    // 板载灯 PC13 低电平亮
#else
const uint8_t PIN_SERVO = 9;
const uint8_t PIN_KEY[3] = {2, 3, 4};   // 锁定、就绪、打开
const uint8_t PIN_HEAD = 5;             // 到位开关
const uint8_t LED_LIT = HIGH;           // 板载灯高电平亮
#endif
const int US_MIN = 500, US_MAX = 2500;  // 允许输出的脉宽
const int US_MID = 1500;                // 装小齿轮时给的脉宽（凸轮环放在行程中间）
const int STEP_US = 5, STEP_MS = 5;     // 慢速：每 5 ms 走 5 µs，约 1000 µs/秒
const int BACKOFF_US = 40;              // 记下一头以后先退回这么多，不再顶着

// 凸轮环转角（°），和 dock/cad/udi1.py 里的 P['th_lock']、P['th_ready']、P['th_open'] 一致。
// 拨销碰到凸轮槽两头时，环转角是 −1° 和 47°。改了 udi1.py 的凸轮参数要同步改这里。
const float TH_END[2] = {-1.0, 47.0};       // 锁定一侧尽头、打开一侧尽头
const float TH_POS[3] = {2.0, 19.0, 44.0};  // 锁定、就绪、打开
const float TH_GUARD = 1.0;                 // 标定以后，指令离两头至少留 1°

enum { P_LOCK, P_READY, P_OPEN };

struct Cfg {
  uint16_t magic;
  uint8_t saved;   // 位 0：已记下锁定一侧尽头；位 1：已记下打开一侧尽头
  int16_t end[2];  // 两头的脉宽（µs）
};
const uint16_t MAGIC = 0x5D02;
Cfg cfg = {MAGIC, 0, {0, 0}};

Servo servo;
int posUs[3] = {0, US_MID, 0};  // 三个工位的脉宽；标定以前只有就绪 = 1500 µs
int curUs = US_MID;             // 当前输出的脉宽
int8_t atPos = -1;              // 当前所在工位，-1 = 不在工位上
bool slow = true;               // 慢速移动，方便观察
bool autoLock = false;          // 就绪时蘑菇头到位后自动锁定
unsigned long captures = 0;     // 自动锁定的次数

bool headOn = false;            // 到位开关（去抖后）
unsigned long headT = 0;        // headOn 上次变化的时间
bool headFresh = false;         // 就绪时蘑菇头新到位，等着自动锁定

uint8_t keyLast[3] = {HIGH, HIGH, HIGH};
unsigned long keyT[3] = {0, 0, 0};

char buf[16];
uint8_t len = 0;
unsigned long lastRx = 0;

const __FlashStringHelper *posName(int8_t p) {
  switch (p) {
    case P_LOCK: return F("锁定");
    case P_READY: return F("就绪");
    case P_OPEN: return F("打开");
    default: return F("不在工位上");
  }
}

bool calibrated() { return (cfg.saved & 3) == 3; }

// 凸轮环转角 th（°）对应的脉宽：两头之间按比例插值
int usAt(float th) {
  float k = (cfg.end[1] - cfg.end[0]) / (TH_END[1] - TH_END[0]);
  return (int)(cfg.end[0] + k * (th - TH_END[0]) + 0.5);
}

void computePos() {
  if (calibrated()) {
    for (uint8_t i = 0; i < 3; i++) posUs[i] = usAt(TH_POS[i]);
  } else {
    posUs[P_LOCK] = posUs[P_OPEN] = 0;
    posUs[P_READY] = US_MID;
  }
}

void updateLed() { digitalWrite(LED_BUILTIN, atPos == P_LOCK ? LED_LIT : !LED_LIT); }

// 开始输出脉冲：先设好脉宽再 attach，第一个脉冲就是 us，不会先跳到 1500
void attachServo(int us) {
#if defined(ARDUINO_ARCH_STM32)
  // STM32 的 Servo 库在 attach 时就按最后一个参数设脉宽（不给就是 1500），而且把小于 544 的数当成角度，所以至少给 544
  servo.attach(PIN_SERVO, US_MIN, US_MAX, us < MIN_PULSE_WIDTH ? MIN_PULSE_WIDTH : us);
#else
  servo.writeMicroseconds(us);
  servo.attach(PIN_SERVO, US_MIN, US_MAX);
#endif
  servo.writeMicroseconds(us);
}

// 停止输出脉冲
void stopServo() {
  servo.detach();
  digitalWrite(PIN_SERVO, LOW);  // 正好在脉冲中间 detach 的话，引脚会停在高电平，这里拉低
}

// 把标定结果存起来（断电不丢）
void saveCfg() {
#if defined(ARDUINO_ARCH_STM32)
  // STM32 用一页闪存模拟 EEPROM。EEPROM.put 每写一个字节就擦写一次整页，所以先写进缓冲区，最后只擦写一次。
  // 擦写闪存的几十毫秒里 CPU 停住，舵机脉冲可能被拉得很长，所以先停掉脉冲，写完再接着输出
  bool on = servo.attached();
  if (on) stopServo();
  eeprom_buffer_fill();
  const uint8_t *b = (const uint8_t *)&cfg;
  for (uint16_t i = 0; i < sizeof(cfg); i++) eeprom_buffered_write_byte(i, b[i]);
  eeprom_buffer_flush();
  if (on) attachServo(curUs);
#else
  EEPROM.put(0, cfg);
#endif
}

// 限制指令范围：标定以前 500–2500 µs；标定以后离凸轮槽两头各留 1°
int limitUs(int us) {
  int lo = US_MIN, hi = US_MAX;
  if (calibrated()) {
    int a = usAt(TH_END[0] + TH_GUARD), b = usAt(TH_END[1] - TH_GUARD);
    lo = min(a, b);
    hi = max(a, b);
  }
  if (us >= lo && us <= hi) return us;
  us = constrain(us, lo, hi);
  if (calibrated()) {
    Serial.println(F("已限位：标定以后不再转到凸轮槽两头（要重新标定，先输入 !）"));
  } else {
    Serial.print(F("已到 "));
    Serial.print(us);
    Serial.println(F(" µs 极限。凸轮环要是还没转到头，说明小齿轮装偏了：输入 r 回到 1500 µs，按 README 第 9 节第 6 步重装"));
  }
  return us;
}

// 转到 us 微秒；p 是目标工位（-1 = 手动位置）；quiet 为真时不打印
void goTo(int us, int8_t p, bool quiet) {
  us = limitUs(us);
  if (!servo.attached()) attachServo(curUs);
  if (slow) {
    while (curUs != us) {
      curUs += constrain(us - curUs, -STEP_US, STEP_US);
      servo.writeMicroseconds(curUs);
      delay(STEP_MS);
    }
  } else {
    curUs = us;
    servo.writeMicroseconds(curUs);
  }
  atPos = p;
  for (uint8_t i = 0; i < 3 && atPos < 0; i++)
    if (posUs[i] == curUs) atPos = i;
  updateLed();
  if (!quiet) {
    Serial.print(F("→ "));
    Serial.print(curUs);
    Serial.print(F(" µs  "));
    Serial.println(posName(atPos));
  }
}

void goPos(uint8_t p, bool quiet) {
  if (posUs[p] == 0) {
    Serial.print(posName(p));
    Serial.println(F("位置要先标定（输入 h 看标定方法）"));
    return;
  }
  goTo(posUs[p], p, quiet);
}

void printCal() {
  Serial.print(F("  锁定 "));
  Serial.print(posUs[P_LOCK]);
  Serial.print(F(" µs，就绪 "));
  Serial.print(posUs[P_READY]);
  Serial.print(F(" µs，打开 "));
  Serial.print(posUs[P_OPEN]);
  Serial.println(F(" µs"));
  Serial.print(F("  两头 "));
  Serial.print(cfg.end[0]);
  Serial.print(F(" / "));
  Serial.print(cfg.end[1]);
  Serial.print(F(" µs，相距 "));
  Serial.print(abs(cfg.end[1] - cfg.end[0]));
  Serial.println(F(" µs（180° 舵机约 1420，270° 舵机约 950）"));
}

// 标定：把当前位置记为一头（e = 0 锁定一侧，1 打开一侧）
void recordEnd(uint8_t e) {
  if (calibrated()) {
    Serial.println(F("已经标定过了。要重新标定，先输入 ! 清除"));
    return;
  }
  if (!servo.attached()) {
    Serial.println(F("现在没有输出脉冲，先转到尽头再记"));
    return;
  }
  cfg.end[e] = curUs;
  cfg.saved |= 1 << e;
  Serial.print(e ? F("已记下打开一侧尽头：") : F("已记下锁定一侧尽头："));
  Serial.print(curUs);
  Serial.println(F(" µs"));
  if (calibrated() && abs(cfg.end[1] - cfg.end[0]) < 600) {
    Serial.print(F("两头只差 "));
    Serial.print(abs(cfg.end[1] - cfg.end[0]));
    Serial.println(F(" µs，不像走完了全程（正常约 950 或 1420 µs），已作废，请重新标定"));
    cfg.saved = 0;
  }
  saveCfg();
  computePos();
  if (!calibrated()) {
    goTo(curUs + (curUs < US_MID ? BACKOFF_US : -BACKOFF_US), -1, true);  // 往行程中间退一点，不再顶着
    Serial.print(F("已退回到 "));
    Serial.print(curUs);
    Serial.println(F(" µs"));
    if (cfg.saved) Serial.println(e ? F("接着转到锁定一侧尽头，输入 L") : F("接着转到打开一侧尽头，输入 O"));
    return;
  }
  goPos(e ? P_OPEN : P_LOCK, true);  // 退到最近的工位
  Serial.println(F("标定完成，已存进 EEPROM（断电不丢）："));
  printCal();
  Serial.println(F("用 l、r、o 逐个检查三个工位，合格标准见 README 第 9 节第 7 步"));
}

void clearCal() {
  cfg.saved = 0;
  saveCfg();
  computePos();
  autoLock = false;
  Serial.println(F("已清除标定，可以转到两头重新标定（电源先限流 1 A）"));
}

void loadCfg() {
  Cfg c;
  EEPROM.get(0, c);
  if (c.magic != MAGIC || c.saved > 3) return;
  for (uint8_t i = 0; i < 2; i++)
    if ((c.saved & (1 << i)) && (c.end[i] < US_MIN || c.end[i] > US_MAX)) return;
  cfg = c;
}

// 读到位开关并去抖；状态变了返回 true
bool updateHead() {
  static bool raw = false;
  static unsigned long rawT = 0;
  bool now = digitalRead(PIN_HEAD) == LOW;
  if (now != raw) {
    raw = now;
    rawT = millis();
  }
  if (atPos != P_READY) headFresh = false;
  if (raw == headOn || millis() - rawT < 30) return false;
  headOn = raw;
  headT = millis();
  headFresh = headOn && autoLock && atPos == P_READY;
  return true;
}

// 有串口输入或按键按下就返回 true（用来中止循环）
bool interrupted() {
  if (Serial.available()) return true;
  for (uint8_t i = 0; i < 3; i++)
    if (digitalRead(PIN_KEY[i]) == LOW) return true;
  return false;
}

void flushInput() {
  delay(20);
  while (Serial.available()) Serial.read();
}

// 循环中止以后：丢掉剩下的输入，正按着的键松开前不再触发
void endLoop() {
  flushInput();
  for (uint8_t i = 0; i < 3; i++) keyLast[i] = digitalRead(PIN_KEY[i]);
  headFresh = false;
}

// 等 ms 毫秒；被中止返回 false
bool waitMs(unsigned long ms) {
  unsigned long t0 = millis();
  while (millis() - t0 < ms) {
    updateHead();
    if (interrupted()) return false;
  }
  return true;
}

// 等到位开关变成 on 并保持 ms 毫秒；被中止返回 false
bool waitHead(bool on, unsigned long ms) {
  for (;;) {
    updateHead();
    if (headOn == on && millis() - headT >= ms) return true;
    if (interrupted()) return false;
  }
}

// 动作循环：锁定 → 打开 → 就绪 → 锁定，每个工位停 0.6 秒
void cycleTest(long n) {
  if (!calibrated()) {
    Serial.println(F("先标定再循环"));
    return;
  }
  if (n <= 0) n = 200;
  Serial.print(F("动作循环 "));
  Serial.print(n);
  Serial.println(F(" 次：锁定 → 打开 → 就绪 → 锁定。输入任意字符或按任意键中止"));
  flushInput();
  const uint8_t seq[3] = {P_OPEN, P_READY, P_LOCK};
  long done = 0;
  goPos(P_LOCK, true);
  bool ok = waitMs(600);
  while (ok && done < n) {
    for (uint8_t k = 0; k < 3 && ok; k++) {
      goPos(seq[k], true);
      ok = waitMs(600);
    }
    if (!ok) break;
    done++;
    if (done % 10 == 0 || done == n) {
      Serial.print(F("  已完成 "));
      Serial.print(done);
      Serial.println(F(" 次"));
    }
  }
  if (!ok) {
    endLoop();
    Serial.print(F("已中止：完成 "));
    Serial.print(done);
    Serial.print(F(" 次，停在"));
    Serial.println(posName(atPos));
  }
}

// 捕获循环：就绪 → 蘑菇头顶到位 → 锁定 → 1 秒后打开 → 蘑菇头拉走 → 就绪 → …
void captureLoop() {
  if (!calibrated()) {
    Serial.println(F("先标定再循环"));
    return;
  }
  Serial.println(F("捕获循环：把被动端顶到底，锁定 1 秒后自动打开，拉出来 1 秒后回到就绪。"));
  Serial.println(F("要接到位开关。输入任意字符或按任意键中止"));
  flushInput();
  unsigned long n = 0;
  for (;;) {
    goPos(P_READY, true);
    if (!waitHead(true, 150)) break;
    goPos(P_LOCK, true);
    if (!waitMs(1000)) break;
    goPos(P_OPEN, true);
    if (!waitHead(false, 1000)) break;
    n++;
    Serial.print(F("  第 "));
    Serial.print(n);
    Serial.println(F(" 次"));
  }
  endLoop();
  Serial.print(F("已中止：完成 "));
  Serial.print(n);
  Serial.print(F(" 次捕获，停在"));
  Serial.println(posName(atPos));
}

void printStatus() {
  Serial.print(F("当前 "));
  Serial.print(curUs);
  Serial.print(F(" µs，"));
  Serial.print(posName(atPos));
  if (!servo.attached()) Serial.print(F("，没有输出脉冲"));
  Serial.println();
  if (calibrated()) {
    printCal();
  } else {
    Serial.print(F("  未标定，只能用就绪 = 1500 µs"));
    if (cfg.saved & 1) {
      Serial.print(F("；已记下锁定一侧尽头 "));
      Serial.print(cfg.end[0]);
      Serial.print(F(" µs"));
    }
    if (cfg.saved & 2) {
      Serial.print(F("；已记下打开一侧尽头 "));
      Serial.print(cfg.end[1]);
      Serial.print(F(" µs"));
    }
    Serial.println();
  }
  Serial.print(F("  到位开关："));
  Serial.print(headOn ? F("到位") : F("未到位"));
  Serial.print(F("；自动锁定："));
  Serial.print(autoLock ? F("开") : F("关"));
  Serial.print(F("，已自动锁定 "));
  Serial.print(captures);
  Serial.print(F(" 次；速度："));
  Serial.println(slow ? F("慢速") : F("全速"));
}

void printHelp() {
  Serial.println(F("命令（输入后回车）："));
  Serial.println(F("  l / r / o   转到 锁定 / 就绪 / 打开（l、o 要先标定）"));
  Serial.println(F("  1500        转到指定脉宽，500–2500 µs"));
  Serial.println(F("  + / -       微调 ±10 µs；+50、-100 这样带数字就走指定的 µs"));
  Serial.println(F("  L / O       标定：把当前位置记为 锁定一侧 / 打开一侧 的尽头"));
  Serial.println(F("  !           清除标定"));
  Serial.println(F("  s           切换 慢速 / 全速"));
  Serial.println(F("  a           开关自动锁定：就绪时蘑菇头顶到位就锁定（要接到位开关）"));
  Serial.println(F("  t           捕获循环：顶进去自动锁定，1 秒后自动打开，拉出来回到就绪（要接到位开关）"));
  Serial.println(F("  c200        动作循环：锁定 → 打开 → 就绪 → 锁定，200 次"));
  Serial.println(F("  x           停止输出脉冲"));
  Serial.println(F("  p / h       状态 / 帮助"));
  Serial.println(F("  循环进行中输入任意字符或按任意键就中止"));
  Serial.println(F("标定（电源先限流 1 A）：用 + / - 一格一格往一头转，凸轮环一停、舵机一响，"));
  Serial.println(F("  马上输入 L 或 O，程序会自己退回一点。锁舌全部缩进去的一头是打开一侧，"));
  Serial.println(F("  锁舌伸着、手指只能推回一点点的一头是锁定一侧。两头都记下以后自动算出三个工位。"));
}

void readKeys() {
  for (uint8_t i = 0; i < 3; i++) {
    uint8_t v = digitalRead(PIN_KEY[i]);
    if (v != keyLast[i] && millis() - keyT[i] > 30) {
      keyT[i] = millis();
      keyLast[i] = v;
      if (v == LOW) goPos(i, false);
    }
  }
}

void runLine() {
  buf[len] = 0;
  len = 0;
  char c = buf[0];
  if (c >= '0' && c <= '9') {
    long us = atol(buf);
    if (us < US_MIN || us > US_MAX) Serial.println(F("脉宽要在 500–2500 µs 之间"));
    else goTo((int)us, -1, false);
    return;
  }
  switch (c) {
    case 'l': goPos(P_LOCK, false); break;
    case 'r': goPos(P_READY, false); break;
    case 'o': goPos(P_OPEN, false); break;
    case 'L': recordEnd(0); break;
    case 'O': recordEnd(1); break;
    case '!': clearCal(); break;
    case '+':
    case '-': {
      int d = 0;
      if (buf[1] >= '0' && buf[1] <= '9') d = atoi(buf + 1);
      else
        for (char *q = buf; *q == c; q++) d += 10;
      goTo(curUs + (c == '+' ? d : -d), -1, false);
      break;
    }
    case 's':
      slow = !slow;
      Serial.println(slow ? F("慢速（约 1000 µs/秒）") : F("全速（舵机自身速度）"));
      break;
    case 'a':
      if (!calibrated()) {
        Serial.println(F("先标定"));
        break;
      }
      autoLock = !autoLock;
      headFresh = false;
      Serial.println(autoLock ? F("自动锁定：开。就绪时把蘑菇头顶到底停一下，就会锁定") : F("自动锁定：关"));
      break;
    case 't': captureLoop(); break;
    case 'c': cycleTest(atol(buf + 1)); break;
    case 'x':
      stopServo();
      atPos = -1;
      updateLed();
      Serial.println(F("已停止输出脉冲。数字舵机停了信号不一定松劲，断电保持试验请直接断开舵机电源"));
      break;
    case 'p': printStatus(); break;
    case 'h':
    case '?': printHelp(); break;
    default: Serial.println(F("不认识的命令，输入 h 看帮助"));
  }
}

void readSerial() {
  while (Serial.available()) {
    char ch = Serial.read();
    lastRx = millis();
    if (ch == '\n' || ch == '\r') {
      if (len) runLine();
    } else if (ch != ' ' && len < sizeof(buf) - 1) {
      buf[len++] = ch;
    }
  }
  if (len && millis() - lastRx > 80) runLine();  // 串口监视器没选行结尾时，停顿 80 ms 也算一条命令
}

void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < 3; i++) pinMode(PIN_KEY[i], INPUT_PULLUP);
  pinMode(PIN_HEAD, INPUT_PULLUP);
  pinMode(LED_BUILTIN, OUTPUT);
  loadCfg();
  computePos();
  // 上电位置：标定过就到锁定，否则到 1500 µs（就绪）。打开串口监视器会让 Arduino 复位，也会回到这里
  atPos = calibrated() ? P_LOCK : P_READY;
  curUs = posUs[atPos];
  attachServo(curUs);  // 上电第一个脉冲就是这个位置
  updateLed();
  Serial.println();
  Serial.println(F("UDI-1 台架测试程序"));
  printHelp();
  printStatus();
}

void loop() {
  readSerial();
  readKeys();
  if (updateHead()) Serial.println(headOn ? F("到位开关：蘑菇头到位") : F("到位开关：蘑菇头离开"));
  if (headFresh && headOn && millis() - headT >= 150) {
    headFresh = false;
    captures++;
    Serial.print(F("蘑菇头到位，自动锁定（第 "));
    Serial.print(captures);
    Serial.println(F(" 次）"));
    goPos(P_LOCK, false);
  }
}
