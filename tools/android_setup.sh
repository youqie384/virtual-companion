#!/usr/bin/env bash
# 给已安装的调试包授予模拟器可验证的特殊访问/运行时权限。
set -euo pipefail
SERIAL="${1:-emulator-5554}"
ADB="${ADB:-adb}"
PKG=com.vc.companion

"$ADB" -s "$SERIAL" shell pm grant "$PKG" android.permission.ACTIVITY_RECOGNITION 2>/dev/null || true
"$ADB" -s "$SERIAL" shell appops set "$PKG" GET_USAGE_STATS allow
"$ADB" -s "$SERIAL" shell cmd notification allow_listener "$PKG/$PKG.sensors.CompanionNotificationListener"
"$ADB" -s "$SERIAL" shell settings put global window_animation_scale 0
"$ADB" -s "$SERIAL" shell settings put global transition_animation_scale 0
"$ADB" -s "$SERIAL" shell settings put global animator_duration_scale 0

echo "permissions configured for $PKG on $SERIAL"
echo "screenshots: adb -s $SERIAL exec-out screencap -p > shot.png"
echo "kill test:   adb -s $SERIAL root && adb -s $SERIAL shell kill -9 \$(adb -s $SERIAL shell pidof $PKG)"
