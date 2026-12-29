#!/usr/bin/env bash
# What virtax runs, once a second. The kernel's own ID is left out of the names.
short() { sed -E 's/unrun-[0-9a-f-]{36}-?//'; }
while true; do
  machines=$(vx machine list | short | awk '{print $1, $2, $4}' | column -t)
  points=$(vx point list | short | awk '{print $1, $2, $NF}' | column -t)
  printf '\033[H$ vx machine list\033[K\n%s\n\n$ vx point list\033[K\n%s\n\033[J' \
    "$(sed 's/$/\x1b[K/' <<< "$machines")" "$(sed 's/$/\x1b[K/' <<< "$points")"
  sleep 1
done
