// 模拟 Arduino Servo 库（avr）的行为：attach 前 writeMicroseconds 也会生效，按 min/max 限幅
#pragma once
#include "Arduino.h"
void sim_servo(int us, bool attached);
class Servo {
 public:
  Servo() {}
  uint8_t attach(int pin) { return attach(pin, 544, 2400); }
  uint8_t attach(int, int mn, int mx) { this->min = (544 - mn) / 4; this->max = (2400 - mx) / 4; on = true; sim_servo(us, on); return 0; }
  void detach() { on = false; sim_servo(us, on); }
  void writeMicroseconds(int v) {
    int lo = 544 - this->min * 4, hi = 2400 - this->max * 4;
    us = v < lo ? lo : (v > hi ? hi : v);
    sim_servo(us, on);
  }
  bool attached() { return on; }
 private:
  int us = 1500;
  bool on = false;
  int8_t min = 0;
  int8_t max = 0;
};
