// 主机上模拟 Arduino 环境，用来跑台架程序的逻辑测试
#pragma once
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <functional>
#include <cmath>
#include <utility>
typedef uint8_t byte;
#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define LED_BUILTIN 13
#define DEC 10
// 与 AVR 核心相同的宏
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define abs(x) ((x)>0?(x):-(x))
#define constrain(amt,low,high) ((amt)<(low)?(low):((amt)>(high)?(high):(amt)))
class __FlashStringHelper;
#define F(s) (reinterpret_cast<const __FlashStringHelper *>(s))

extern uint64_t g_us;
void sim_advance(uint64_t us);
inline unsigned long millis() { sim_advance(20); return (unsigned long)(g_us / 1000); }
inline unsigned long micros() { sim_advance(20); return (unsigned long)g_us; }
inline void delay(unsigned long ms) { sim_advance((uint64_t)ms * 1000); }
void pinMode(uint8_t, uint8_t);
void digitalWrite(uint8_t, uint8_t);
int digitalRead(uint8_t);

struct SerialMock {
  std::string out;
  void begin(long) {}
  int available();
  int read();
  void put(const std::string &s);
  size_t print(const char *s) { put(s); return 0; }
  size_t print(const __FlashStringHelper *s) { put((const char *)s); return 0; }
  size_t print(char c) { put(std::string(1, c)); return 0; }
  size_t print(int v) { put(std::to_string(v)); return 0; }
  size_t print(unsigned v) { put(std::to_string(v)); return 0; }
  size_t print(long v) { put(std::to_string(v)); return 0; }
  size_t print(unsigned long v) { put(std::to_string(v)); return 0; }
  size_t print(double v, int d = 2) { char b[32]; snprintf(b, 32, "%.*f", d, v); put(b); return 0; }
  template <class T> size_t println(T v) { print(v); put("\n"); return 0; }
  size_t println(double v, int d) { print(v, d); put("\n"); return 0; }
  size_t println() { put("\n"); return 0; }
};
extern SerialMock Serial;
