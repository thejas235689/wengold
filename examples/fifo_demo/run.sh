#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p waves build
verilator --Mdir build/obj_dir --binary -CFLAGS "-std=c++20" --timing --trace --assert --top-module fifo_tb -j 2 -f sim.f
./build/obj_dir/Vfifo_tb
