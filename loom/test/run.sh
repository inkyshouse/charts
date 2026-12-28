#!/bin/sh
set -e
cd "$(dirname "$0")"
g++ -std=c++17 -O1 -Wall -Wextra -Wno-misleading-indentation -fsanitize=address,undefined test_loom.cpp -o test_loom
./test_loom
