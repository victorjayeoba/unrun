#!/usr/bin/env bash
# What virtax runs, once a second.
short() { sed -E 's/(unrun)-[0-9a-f-]{36}/\1/'; }
printf '\033[?25l'
while true; do
  machines=$(vx machine list | short | awk '{print $1, $2, $4}' | column -t)
  points=$(vx point list | short | awk '{print $1, $2, $NF}' | column -t)
  shown="# once a second, with the names shortened

\$ vx machine list
$machines

\$ vx point list
$points"
  printf '\033[H%s\n\033[J' "$(sed 's/$/\x1b[K/' <<< "$shown")"
  sleep 1
done
