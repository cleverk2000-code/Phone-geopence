#!/usr/bin/env bash
set -euo pipefail
p=local.fotoo.geopense
adb install -r "${1:?Path to test-signed APK required}"
for dark in no yes; do
  adb shell cmd uimode night "$dark"
  adb logcat -c
  adb shell am force-stop "$p"
  adb shell am start -W -n "$p/.Main"
  sleep 4
  adb logcat -d -b crash
  adb shell dumpsys activity activities | grep -E '(ResumedActivity:|topResumedActivity).*local.fotoo.geopense'
  adb shell uiautomator dump /sdcard/geopense-smoke.xml >/dev/null
  adb pull /sdcard/geopense-smoke.xml "$RUNNER_TEMP/geopense-smoke.xml" >/dev/null
  grep -q 'text="Phone Geopense"' "$RUNNER_TEMP/geopense-smoke.xml"
  grep -q 'text="동기화 상태"' "$RUNNER_TEMP/geopense-smoke.xml"
  echo "GEOPENSE_ANDROID_LAUNCH_PASSED night=$dark"
done

# Give only the regular scoped permissions to the disposable emulator.
adb shell pm grant "$p" android.permission.READ_MEDIA_IMAGES
adb shell pm grant "$p" android.permission.ACCESS_MEDIA_LOCATION
adb shell am force-stop "$p"
adb logcat -c
adb shell am start -W -n "$p/.Main"
size="$(adb shell wm size | grep -oE '[0-9]+x[0-9]+' | tail -1 | tr -d '\r')"
w="${size%x*}"; h="${size#*x}"
xy=""
for i in 1 2 3 4; do
  adb shell input swipe "$((w/2))" "$((h*84/100))" "$((w/2))" "$((h*28/100))" 420
  adb shell uiautomator dump /sdcard/geopense-controls.xml >/dev/null
  adb pull /sdcard/geopense-controls.xml "$RUNNER_TEMP/geopense-controls.xml" >/dev/null
  xy="$(python3 - "$RUNNER_TEMP/geopense-controls.xml" <<'PY'
import re, sys, xml.etree.ElementTree as ET
for n in ET.parse(sys.argv[1]).iter("node"):
    if n.get("text") == "저장하고 시작" and n.get("clickable") == "true":
        a,b,c,d = map(int,re.findall(r"\d+",n.get("bounds")))
        if a<c and b<d:
            print((a+c)//2,(b+d)//2)
            break
PY
)"
  [ -z "$xy" ] || break
done
[ -n "$xy" ]
read -r x y <<< "$xy"
adb shell input tap "$x" "$y"
sleep 3
adb logcat -d -b crash > "$RUNNER_TEMP/geopense-crash.txt"
cat "$RUNNER_TEMP/geopense-crash.txt"
! grep -q 'FATAL EXCEPTION' "$RUNNER_TEMP/geopense-crash.txt"
adb shell dumpsys activity activities | grep -E '(ResumedActivity:|topResumedActivity).*local.fotoo.geopense'
adb shell dumpsys jobscheduler | grep -E 'JOB.*local.fotoo.geopense'
echo 'GEOPENSE_SCHEDULE_SAVE_PASSED'
