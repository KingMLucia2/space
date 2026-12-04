#!/bin/bash
# 在电脑上模拟运行台架程序：舵机 + 凸轮环模型（两头在 −1° 和 47° 挡住）+ 模拟操作员，
# 检查标定、限位、上电位置、输入处理、循环中止、自动锁定和捕获循环。改了 udi1_bench.ino 以后跑一遍。
# 用法：bash run.sh          需要 g++（C++17）。每个场景的完整输出在 build/ 里。
set -e
cd "$(dirname "$0")"
mkdir -p build
g++ -std=c++17 -O1 -Wall -Wno-unused-function -I. sim.cpp -o build/sim
rm -f build/eeprom.bin
fail=0
run() {
  local log="build/$(echo "$*" | tr ' /' '__').log"
  if ! ./build/sim "$@" > "$log" 2>&1; then fail=1; fi
  grep -E '^==|\[失败\]' "$log"
}
run cal 180 1 23 build/eeprom.bin     # 180° 舵机，小齿轮装在行程中间；标定结果给后面两个场景用
run boot 180 1 23 build/eeprom.bin    # 已标定：上电直接到锁定
run loops 180 1 23 build/eeprom.bin   # 动作循环、中止、自动锁定、捕获循环、x、!
run cal 180 -1 23                     # 舵机反向
run cal 270 1 23                      # 270° 舵机
run cal 270 -1 19                     # 270° 舵机反向，小齿轮按就绪位装
run cal 180 1 15                      # 小齿轮装偏一个多齿
run limit 180 1 10                    # 装偏太多，转到 2500 µs 还到不了头
run typing 180 1 23                   # 逐字输入、+ / - 微调、两头太近作废
if [ $fail = 0 ]; then echo "全部通过"; else echo "有失败的场景，详情见 build/*.log"; exit 1; fi
