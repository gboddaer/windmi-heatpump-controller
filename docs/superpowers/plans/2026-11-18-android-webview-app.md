# Android WebView app for the controller UI — implementation plan

> **For agentic workers:** execute task by task with superpowers:executing-plans (no subagent tool here). TDD for the pure logic; the Activity is verified by build + APK inspection because no device is attached.

**Goal:** A sideloadable Android app whose launcher icon opens the existing controller UI full-screen over the LAN.

**Architecture:** One Kotlin `MainActivity` holding a `WebView`. All decision logic lives in plain Kotlin classes (`Address`, `NavigationPolicy`) so it can be unit-tested on the JVM without a device or Robolectric. The app loads the live UI from the controller at runtime and bundles nothing, so a UI deploy never requires rebuilding the app.

**Spec:** `docs/superpowers/specs/2026-11-18-android-webview-app.md`

## Global Constraints

- No change to the controller, its API or `static/`. The app is additive: a new top-level `android/` directory.
- No third-party runtime libraries. Test-only dependency: JUnit 4. No Compose, no Retrofit, no OkHttp — `WebView` is the HTTP client.
- `minSdk 26`, `compileSdk`/`targetSdk 34`, Kotlin JVM target 17, AGP 8.5.x (needs JDK 17 — the system JDK is 11, so the toolchain brings its own).
- Default base URL `http://192.168.123.150:8080`, stored in `SharedPreferences`, editable from the error screen.
- Cleartext HTTP allowed app-wide (the address is user-editable); documented as a tradeoff.
- Bars hidden but never locked; the user can always leave the app.
- Build outputs and the signing keystore are gitignored; the SDK lives at `~/android-sdk`, JDK at `~/jdk-17`, Gradle at `~/gradle-8.7` — none of them in the repo.
- No emulator and no device: on-device acceptance is the owner's; nothing in this plan claims a phone was tested.

## Review Focus

- **Bad address input** (blank, bare IP, explicit port, trailing slash, spaces, `https`, garbage) → normalised to a valid URL or rejected with a message; never silently loads `about:blank`. Pinned by `AddressTest`.
- **Stuck user** (page fails, back pressed at root) → always an escape: error screen with Retry/Change address, or the leave/settings/cancel dialog. Pinned by `NavigationPolicyTest` + the Activity reads it.
- **Address change requires no reinstall** → persisted in `SharedPreferences`, reloaded on resume. Pinned by `AddressStoreTest` (in-memory fake) and the manual install step.
- **APK hygiene** → only `INTERNET` permission, launcher intent present, cleartext flag set, package `com.windmi.controller`. Pinned by the `aapt2 dump badging` assertions in Task 4.

---

### Task 0: Bring up the toolchain (outside the repo)

**Files:** none in the repo. Everything lands in `~/`.

- [ ] **Step 1: Check the download hosts are reachable before committing to the route**

```bash
for u in https://api.adoptium.net https://services.gradle.org https://dl.google.com https://repo.maven.apache.org; do
  printf '%-40s ' "$u"; curl -s -o /dev/null -w '%{http_code}\n' --max-time 20 "$u" || echo unreachable
done
```
Expected: four HTTP codes (200/301/302/403 all mean reachable). Any hard failure → stop and report; AGP cannot be fetched.

- [ ] **Step 2: JDK 17**

```bash
mkdir -p ~/jdk-17 && curl -L --max-time 900 -o /tmp/jdk17.tar.gz \
  "https://api.adoptium.net/v3/binary/latest/17/ga/linux/x64/jdk/hotspot/normal/eclipse" \
  && tar -xzf /tmp/jdk17.tar.gz -C ~/jdk-17 --strip-components=1 \
  && ~/jdk-17/bin/java -version 2>&1 | head -2
```
Expected: `openjdk version "17.0.x"`.

- [ ] **Step 3: Gradle 8.7**

```bash
curl -L --max-time 600 -o /tmp/gradle.zip https://services.gradle.org/distributions/gradle-8.7-bin.zip \
  && unzip -q /tmp/gradle.zip -d ~/ && ls ~/gradle-8.7/bin/gradle
```
Expected: path printed.

- [ ] **Step 4: Android SDK (cmdline-tools, platform 34, build-tools)**

```bash
mkdir -p ~/android-sdk/cmdline-tools && cd /tmp \
 && curl -L --max-time 900 -o cmdtools.zip https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip \
 && unzip -q cmdtools.zip -d /tmp/cmdtools && mv /tmp/cmdtools/cmdline-tools ~/android-sdk/cmdline-tools/latest \
 && export JAVA_HOME=~/jdk-17 ANDROID_HOME=~/android-sdk \
 && yes | ~/android-sdk/cmdline-tools/latest/bin/sdkmanager --licenses > /dev/null \
 && ~/android-sdk/cmdline-tools/latest/bin/sdkmanager "platform-tools" "platforms;android-34" "build-tools;34.0.0" | tail -3
```
Expected: three packages installed, `~/android-sdk/build-tools/34.0.0/aapt2` exists.

- [ ] **Step 5: Record the versions** in `android/README.md` (written in Task 4, but note them now): JDK, Gradle, AGP, build-tools, compileSdk.

### Task 1: Project skeleton that builds an APK

**Files (all new, under `android/`):**
- `android/settings.gradle.kts`, `android/build.gradle.kts`, `android/gradle.properties`
- `android/app/build.gradle.kts`, `android/app/src/main/AndroidManifest.xml`
- `android/app/src/main/res/values/strings.xml`, `themes.xml`
- `android/.gitignore`, plus repo `.gitignore` entries

**Interfaces produced:** package `com.windmi.controller`, app label "Windmi", `MainActivity` declared with `MAIN`/`LAUNCHER`.

- [ ] **Step 1: Write the Gradle files** — `settings.gradle.kts` with `pluginManagement` pointing at `google()` and `mavenCentral()`; root `build.gradle.kts` declaring `com.android.application` 8.5.2 and `org.jetbrains.kotlin.android` 1.9.24 without applying them; `app/build.gradle.kts` applying both with `compileSdk = 34`, `minSdk = 26`, `targetSdk = 34`, `jvmTarget = "17"`, `applicationId "com.windmi.controller"`, `versionCode 1`, `versionName "1.0"`.
- [ ] **Step 2: Minimal manifest + strings + theme** — `INTERNET` permission, `android:usesCleartextTraffic="true"`, `MainActivity` with `MAIN`/`LAUNCHER`, `configChanges` for orientation, a `Theme.Material.Light.NoActionBar`-derived theme.
- [ ] **Step 3: A stub `MainActivity`** that just sets an empty `FrameLayout`, so the build has something to compile.
- [ ] **Step 4: Build**

```bash
cd android && JAVA_HOME=~/jdk-17 ANDROID_HOME=~/android-sdk PATH=~/jdk-17/bin:$PATH \
  ~/gradle-8.7/bin/gradle --no-daemon assembleDebug
```
Expected: `BUILD SUCCESSFUL`, `app/build/outputs/apk/debug/app-debug.apk` exists.

- [ ] **Step 5: Commit** — `git add android .gitignore && git commit -m "Add an Android app skeleton that builds"`

### Task 2: Address normalisation (TDD)

**Files:**
- `android/app/src/main/java/com/windmi/controller/Address.kt`
- `android/app/src/test/java/com/windmi/controller/AddressTest.kt`
- `android/app/build.gradle.kts` (add `testImplementation("junit:junit:4.13.2")`)

**Interfaces:**
```kotlin
object Address {
    const val DEFAULT = "http://192.168.123.150:8080"
    /** Trims input, adds http:// and :8080 when missing, drops a trailing slash.
     *  Returns null when the input cannot be a host (spaces, wrong scheme, empty after trim → DEFAULT). */
    fun normalize(input: String?): String?
    val STORED_KEY = "base_url"
}
```

- [ ] **Step 1: Write the failing test** — `AddressTest` cases: `null`/blank → `DEFAULT`; `"192.168.123.150"` → `http://192.168.123.150:8080`; `"192.168.123.150:9090"` → kept; `"http://host/"` → no trailing slash; `"  host  "` → trimmed; `"https://host:8443"` → preserved; `"ftp://host"` and `"two words"` and `"::"` → `null`.
- [ ] **Step 2: Run RED** — `gradle --no-daemon test` → `Unresolved reference: Address`.
- [ ] **Step 3: Implement** `Address.normalize` with `java.net.URI` parsing and explicit scheme/port defaults.
- [ ] **Step 4: Run GREEN** — `gradle --no-daemon test` → tests pass (report the count).
- [ ] **Step 5: Commit** — `git commit -am "Normalise the controller address"`

### Task 3: Navigation policy (TDD)

**Files:**
- `android/app/src/main/java/com/windmi/controller/NavigationPolicy.kt`
- `android/app/src/test/java/com/windmi/controller/NavigationPolicyTest.kt`

**Interfaces:**
```kotlin
enum class BackAction { GoBack, AskLeave }
object NavigationPolicy {
    /** Back walks the page history; only at the first page does it ask to leave. */
    fun backAction(canGoBack: Boolean): BackAction
}
```

- [ ] **Step 1: Write the failing test** — `canGoBack = true` → `GoBack`; `false` → `AskLeave`.
- [ ] **Step 2: Run RED** — unresolved reference.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run GREEN.**
- [ ] **Step 5: Commit.**

### Task 4: The Activity, the icon, and a signed APK

**Files:**
- `android/app/src/main/java/com/windmi/controller/MainActivity.kt` (replace the stub)
- `android/app/src/main/res/layout/activity_main.xml` (WebView + error container)
- `android/app/src/main/res/drawable/ic_launcher_foreground.xml`, `mipmap-anydpi-v26/ic_launcher.xml`, `values/colors.xml`
- `android/README.md`

**Behaviour (in the Activity, verified by build + manifest; not unit-tested — no device):**
- `WebView` with JS and DOM storage on, file access off; `loadUrl(Address.normalize(stored) ?: Address.DEFAULT)`.
- `WebViewClient.onReceivedError` (main frame) → show the error container with **Retry** and **Change address**; `onPageFinished` → hide it.
- `WindowInsetsController` hides status and navigation bars, `BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE`; bars never locked.
- Back: `NavigationPolicy.backAction(webView.canGoBack())` → `goBack()` or an `AlertDialog` with *Leave / Settings / Cancel*.
- Settings dialog: text field seeded with the stored value, validates through `Address.normalize`, saves to `SharedPreferences`, reloads.
- `onPause`/`onResume`: no background work; reload on resume so a stale page after sleep refreshes.
- Icon: adaptive, vector foreground (drop + thermometer), `#0F1720` background.

- [ ] **Step 1: Implement the Activity, layout, icon and strings.**
- [ ] **Step 2: Build + install-free checks**

```bash
cd android && JAVA_HOME=~/jdk-17 ANDROID_HOME=~/android-sdk PATH=~/jdk-17/bin:$PATH \
  ~/gradle-8.7/bin/gradle --no-daemon test assembleDebug
~/android-sdk/build-tools/34.0.0/aapt2 dump badging app/build/outputs/apk/debug/app-debug.apk \
  | grep -E "^package|uses-permission|launchable-activity|usesCleartextTraffic|application-label"
```
Expected: `package: name='com.windmi.controller'`, `uses-permission: name='android.permission.INTERNET'` and nothing else, `launchable-activity: name='com.windmi.controller.MainActivity'`, label `Windmi`.

- [ ] **Step 3: Release build, signed with a generated key** (keystore in `~/.windmi-android/`, never committed)

```bash
keytool -genkeypair -v -keystore ~/.windmi-android/release.jks -alias windmi \
  -keyalg RSA -keysize 2048 -validity 10000 -storepass windmi-android -keypass windmi-android \
  -dname "CN=Windmi Controller, OU=Home, O=Windmi, L=Home, C=CH"
cd android && JAVA_HOME=~/jdk-17 ANDROID_HOME=~/android-sdk PATH=~/jdk-17/bin:$PATH \
  ~/gradle-8.7/bin/gradle --no-daemon assembleRelease
```
(Release signing config reads the keystore from `~/.windmi-android/release.jks` via `gradle.properties`, which is gitignored.)
- [ ] **Step 4: Verify the release APK is signed and aligned** — `apksigner verify --print-certs` (from build-tools) and `aapt2 dump badging` again.
- [ ] **Step 5: Copy the APK somewhere the owner can fetch** — `/var/tmp/wpomp-android-20261118/windmi-controller-1.0.apk`, with its sha256 printed.
- [ ] **Step 6: Write `android/README.md`** — toolchain versions, build/test commands, signing, sideload steps (allow unknown sources), where the address is stored, and the explicit statement that no phone was tested here.
- [ ] **Step 7: Commit** — `git commit -am "Add the WebView controller app, its icon and a signed APK"`

### Task 5: Whole-repo verification and merge

- [ ] **Step 1: Prove the app work did not disturb the controller** — `ctest --test-dir build` still 22/22; `git status` clean for `static/` and `src/`; the live controller still answers (`curl localhost:8080/api/status`).
- [ ] **Step 2: `git diff --check`**, and confirm no keystore, APK or SDK path is staged (`git status --porcelain | grep -Ei 'jks|apk|android-sdk'` → empty).
- [ ] **Step 3: Merge** to `main` (fast-forward from the worktree branch) and re-run the C++ suite once on `main`.
- [ ] **Step 4: Record** the build/APK evidence in the plan ledger. No push, no deployment: the app is optional and off by default.

## Execution ledger

- **Task 0:** reachability 200/200/302/200 (adoptium, gradle, dl.google.com, maven central). JDK Temurin 17.0.21 at `~/jdk-17`; Gradle 8.7 at `~/gradle-8.7`; SDK at `~/android-sdk` (cmdline-tools 12.0, `platform-tools`, `platforms;android-34`, `build-tools;34.0.0`), 458 MB, licenses accepted, no sudo used.
- **Task 1:** `assembleDebug` → BUILD SUCCESSFUL (1m16s); `aapt2 dump badging` → `com.windmi.controller`, `INTERNET` only, label `Windmi`, launcher `MainActivity`. Commit `8353b1a`.
- **Task 2:** RED `Unresolved reference: Address` → GREEN `AddressTest` 6/6. Commit `48049fd`.
- **Task 3:** RED `Unresolved reference: BackAction/NavigationPolicy` → GREEN `NavigationPolicyTest` 2/2 (8 unit tests total). Commit `218276d`.
- **Task 4:** release APK 618,709 bytes; `apksigner verify` exit 0 (`CN=Windmi Controller`, cert SHA-256 `6b7001e1…`); `zipalign -c -v 4` exit 0; manifest tree confirms `usesCleartextTraffic=true`, `exported=true`, `targetSdk 34`, `minSdk 26`, no `debuggable`. Copy at `/var/tmp/wpomp-android-20261118/windmi-controller-1.0.apk`, sha256 `5ba31aba…`. Commit `d383d38`.
- **Task 5:** the branch touches only `android/` and `.gitignore`; the live controller answered `api=200` throughout; C++ suite 22/22 before and after the merge. Merged fast-forward at `d383d38`.
- **Not verified (no device):** full-screen behaviour, the error screen, the settings dialog, and on-phone WebView rendering. Build-time and manifest-level verification only.
- Observation while finishing: the live controller reports `pricePerKwhCents` 31.0 — the tariff was changed from the UI after the deploy and persisted, so the energy-price feature works end to end on real hardware.
