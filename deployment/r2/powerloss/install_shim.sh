#!/bin/sh
# Build plshim.so and install it for EVERY process in this container.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
PLSHIM_BYPASS=1 g++ -x c -std=gnu11 -O2 -fPIC -shared -Wall -Wno-format-truncation -o /usr/local/lib/plshim.so "$HERE/plshim.c" -ldl
echo /usr/local/lib/plshim.so > /etc/ld.so.preload
