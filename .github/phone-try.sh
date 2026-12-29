#!/usr/bin/env bash
# Temporary: the phone app's background service without a computer, on an emulator.
P=com.notifybridge; bad=0; mkdir -p phone-out
ok() { if [ "$1" = 0 ]; then echo "PASS  $2"; else echo "FAIL  $2"; bad=$((bad+1)); fi; }
service() { adb shell dumpsys activity services $P | grep -A25 'ConnectionService' | grep -q 'isForeground=true'; }
shot() { adb exec-out screencap -p > "phone-out/$1.png"; }
adb logcat -c
adb install ../old/android/app/build/outputs/apk/debug/app-debug.apk; ok $? 'the 1.2.1 app installs'
for p in BLUETOOTH_CONNECT BLUETOOTH_SCAN POST_NOTIFICATIONS NEARBY_WIFI_DEVICES; do adb shell pm grant $P android.permission.$p; done
adb shell am start -W -n $P/.MainActivity >/dev/null; sleep 4; adb shell am force-stop $P
printf '%s' '<?xml version="1.0" encoding="utf-8" standalone="yes" ?><map><string name="addr">AA:BB:CC:DD:EE:FF</string><string name="name">Old laptop</string></map>' > prefs.xml
adb push prefs.xml /data/local/tmp/prefs.xml >/dev/null; adb shell chmod 644 /data/local/tmp/prefs.xml
adb shell run-as $P mkdir -p shared_prefs; adb shell "run-as $P sh -c 'cat /data/local/tmp/prefs.xml > shared_prefs/notify_bridge.xml'"
adb install -r android/app/build/outputs/apk/debug/app-debug.apk; ok $? 'this one installs over it'
adb shell cmd notification allow_listener $P/$P.NotificationForwarder; sleep 5
service; ok $? 'after an update the service starts without opening the app'
adb shell am start -W -n $P/.MainActivity >/dev/null; sleep 5; shot main
service; ok $? 'the service is up with the computer away'
adb shell dumpsys notification --noredact | grep -q 'Waiting for Old laptop'; ok $? 'and says it waits for the computer'
adb shell input keyevent HOME; sleep 2
T=$(adb shell am stack list 2>/dev/null | grep -B0 "$P/" | sed -n 's/.*taskId=\([0-9]*\).*/\1/p' | head -1); echo "task $T"
adb shell am stack remove "$T" 2>/dev/null || adb shell am task remove "$T"; sleep 45
service; ok $? 'it stays after the app is swiped away, through failed attempts to connect'
adb shell cmd statusbar expand-notifications; sleep 2; shot notices; adb shell cmd statusbar collapse
adb shell cmd deviceidle whitelist +$P >/dev/null; adb shell am start -W -n $P/.MainActivity >/dev/null; sleep 3; shot allowed
adb reboot; adb wait-for-device; until [ "$(adb shell getprop sys.boot_completed | tr -d '\r')" = 1 ]; do sleep 2; done; sleep 25
service; ok $? 'and is back after a restart'
adb logcat -d > phone-out/log.txt; adb logcat -b crash -d > phone-out/crash.txt
grep -A12 'FATAL EXCEPTION' phone-out/log.txt phone-out/crash.txt | grep -q $P; [ $? != 0 ]; ok $? 'no crash'
grep -h 'PhoneLink' phone-out/log.txt | tail -20; echo "phone: $bad failed"; exit $bad
