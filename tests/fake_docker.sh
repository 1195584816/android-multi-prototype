#!/bin/bash
# fake docker for watchdog tests
S="${FAKE_DOCKER_STATE:?}"
case "$1" in
  ps) printf 'redroid-1\nredroid-2\nother\n';;
  exec)
    name=$2; shift 2
    cmd="$*"
    case "$cmd" in
      *getprop\ sys.boot_completed*) echo 1;;
      *pidof\ system_server*) echo 123;;
      *screencap*)
        n=$(cat "$S/gfx-$name" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$S/gfx-$name"
        if [[ "$name" == "redroid-2" && $n -ge 2 ]]; then echo "E gralloc-mapper is missing"; exit 134; fi;;
      */system/bin/sh\ -c*)
        n=$(cat "$S/m-$name" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$S/m-$name"
        if [[ "$name" == "redroid-2" ]]; then echo "600,$((100+n*80)),$((40+n*60)),321,30"; else echo "500,100,40,222,30"; fi;;
      *) echo "fake $cmd";;
    esac;;
  restart) echo "$2" >> "$S/restarts"; echo "$2";;
  *) echo "fake docker $*";;
esac
