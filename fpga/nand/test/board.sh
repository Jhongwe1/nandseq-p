#!/bin/sh
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
#
# board.sh PROGRAM PATIENCE QUESTIONS: a whole board in simulation (fpga/boards/acorn.mk, sims), and fpga/play.py at the other end of its serial port. PATIENCE: how many
# times slower than a real board this one is
set -e
nand=$(cd "$(dirname "$0")/.." && pwd)
folder=$(mktemp -d)
"$1" "$folder/port" > "$folder/log" &
pid=$!
trap 'kill $pid 2> /dev/null; rm -r "$folder"' EXIT
while [ ! -e "$folder/port" ]; do sleep 0.1; done
python3 "$nand/../play.py" "$3" "$folder/answers.txt" --port "$folder/port" --patience "$2"
python3 "$nand/judge.py" "$folder/answers.txt"
