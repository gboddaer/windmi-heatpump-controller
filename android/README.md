# Windmi controller — Android app

A launcher icon that opens the controller's web UI full-screen on a phone, with
no browser chrome. It bundles nothing: the page is fetched from the controller
every launch, so UI changes deployed on the controller appear in the app without
rebuilding it.

## What it does

- Loads `http://192.168.123.150:8080` by default, full screen (status and
  navigation bars hidden, swipe-revealable — never locked).
- Back walks the page history; on the first page it offers **Leave / Settings /
  Cancel**.
- If the controller cannot be reached, a native screen offers **Retry** and
  **Change address** instead of a blank page.
- The address is stored on the phone (`SharedPreferences`, key `base_url`), so a
  DHCP change is fixed in the app, not by a rebuild.

## What it does not do

No notifications, no background service, no widget, no remote access outside the
LAN, no bundled/offline copy. The API has no authentication, so the app permits
plain HTTP (`usesCleartextTraffic="true"`) and only ever contacts the address the
owner enters.

## Toolchain used

| Component | Version |
| --- | --- |
| JDK | Temurin 17.0.21 (Gradle/AGP need 17; the system JDK is 11) |
| Gradle | 8.7 |
| Android Gradle Plugin | 8.5.2 |
| Kotlin | 1.9.24 |
| compileSdk / targetSdk | 34 |
| minSdk | 26 (Android 8.0) |
| build-tools | 34.0.0 |

Installed outside the repo: `~/jdk-17`, `~/gradle-8.7`, `~/android-sdk`
(`platform-tools`, `platforms;android-34`, `build-tools;34.0.0`).

## Build

```bash
export JAVA_HOME=~/jdk-17 ANDROID_HOME=~/android-sdk PATH=~/jdk-17/bin:$PATH
cd android
~/gradle-8.7/bin/gradle --no-daemon test assembleDebug
```

Unit tests cover the address normaliser and the back-button policy; they run on
the JVM, so no device or emulator is needed.

## Signing

The release build signs with a keystore kept outside the repo
(`~/.windmi-android/release.jks`, alias `windmi`, password in
`WINDMI_KEYSTORE_PASSWORD` or default `windmi-android`). Create it once:

```bash
mkdir -p ~/.windmi-android
keytool -genkeypair -v -keystore ~/.windmi-android/release.jks -alias windmi \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -storepass windmi-android -keypass windmi-android \
  -dname "CN=Windmi Controller, OU=Home, O=Windmi, L=Home, C=CH"

cd android && ~/gradle-8.7/bin/gradle --no-daemon assembleRelease
```

The APK lands at `app/build/outputs/apk/release/app-release.apk`. Never commit
the keystore or an APK; both are gitignored. Keep the keystore: Android only
accepts an update signed with the same key.

## Install on the phone

1. Copy `app-release.apk` to the phone (USB, `adb install`, or a local download).
2. Open it and allow "install unknown apps" for the file manager or browser used.
3. Launch **Windmi**. If the controller is at a different address, wait for the
   *Controller not reachable* screen and tap **Change address**.

## Verifying a build without a device

```bash
BT=~/android-sdk/build-tools/34.0.0
$BT/apksigner verify --print-certs app/build/outputs/apk/release/app-release.apk
$BT/aapt2 dump badging app/build/outputs/apk/release/app-release.apk \
  | grep -E '^package|uses-permission|launchable-activity'
```

Expected: package `com.windmi.controller`, `INTERNET` as the only permission,
launcher activity `com.windmi.controller.MainActivity`.

**No phone or emulator was available where this was built**, so the on-device
experience — full-screen behaviour, the error screen, and the settings dialog —
has not been observed by the author; it is a build-time and manifest-level
verification only.
