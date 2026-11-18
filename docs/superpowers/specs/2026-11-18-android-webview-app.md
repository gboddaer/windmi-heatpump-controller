# Android app for the controller UI — design (small change)

- Date: 2026-11-18
- Status: proposed, awaiting approval
- Branch: to be created from `main` (`b6e980c`)

## Intent and why

The owner wants the existing web UI on the phone as a tappable icon that opens
full-screen — no browser URL bar, no tabs. Notifications, widgets and remote
access are explicitly out of scope. The UI itself stays exactly as it is: it is
served by the controller, so it never goes stale.

## Goals

- A launcher icon that opens the controller UI full-screen.
- All existing behaviour works unchanged: live status, mode/targets, schedule
  editor, Diagnostics and the energy price card.
- The controller address is changeable on the device, so a DHCP change does not
  brick the app.
- The user can always leave the app; nothing traps them in it.

## Non-goals

- Notifications, alarms, background service, widget, lock-screen data.
- Remote access outside the LAN, authentication, HTTPS/TLS.
- Bundled/offline copy of the UI, Play Store publishing, iOS.
- Any change to the controller, its API or the web UI.

## Approaches considered

- **A. Hand-written Kotlin WebView app (picked)** — one Activity, Gradle project,
  no third-party dependencies. Loads the LAN URL, hides system chrome, handles
  back. Smallest thing that does the job; the UI stays server-side so there is
  nothing to keep in sync.
- **B. Capacitor wrapper** — generates the Android project from npm. More moving
  parts and a JS build step for the same result; worth it only if native plugins
  (notifications, widget) were coming, which they are not.
- **C. "Add to Home screen" shortcut** — free today, but it opens Chrome with the
  URL bar and tab strip, so it fails the one requirement that matters.

## Decided

- Kotlin, single `MainActivity`, `WebView`, no Compose, no third-party libraries.
  `minSdk 26`, `targetSdk` current, portrait and landscape both allowed.
- The page is loaded from the controller at runtime; nothing is bundled. Default
  `http://192.168.123.150:8080`, editable in an in-app settings screen and stored
  in `SharedPreferences`.
- Full screen: status and navigation bars hidden via `WindowInsetsController`
  (swipe-revealable, never locked) and no action bar.
- Cleartext HTTP is permitted app-wide, because the address is user-configurable
  and the app only ever talks to the one URL entered. Documented as a tradeoff;
  the API has no authentication today and anyone on the LAN can already reach it.
- Reachability and escape: when the page fails to load, a native error screen
  offers **Retry** and **Change address**; back at the first page offers
  **Leave / Settings / Cancel**. So the settings screen is exactly where a owner
  needs it (when the address is wrong) without a permanent floating button over
  the UI.
- Icon: a generated adaptive icon (vector, water drop + thermometer); the repo
  has no logo to reuse.
- Signed with a self-signed release key made by `keytool` (present); sideloaded,
  no Play Store. Build output and keystore stay out of git.
- Repo layout: new top-level `android/` directory. The Android SDK lives at
  `~/android-sdk`, outside the repo, and is not committed.

## Open items and risks

- **The Android SDK is not installed** (only Java 11 and an NDK). Building needs
  `cmdline-tools` + platform + build-tools, ~3 GB, downloaded into the home
  directory — no sudo needed. Without network access to Google's repository,
  this design cannot proceed.
- **No device or emulator is attached**, so I can verify the build and the APK
  manifest statically but not the on-phone experience. Final acceptance is the
  owner installing the APK.
- Android System WebView version varies by phone; the UI already runs in mobile
  Chrome, so this is low risk rather than none.
- The controller address is assumed to stay on the LAN; the app cannot reach it
  from mobile data (by design).

## Acceptance

Tap the icon on the phone → the controller UI fills the screen with no browser
chrome; status updates live; mode, targets, schedule and the energy price card
all work; back at the first page lets you leave; a wrong address lands on the
error screen with **Change address**; the APK installs on Android 8 and later.

## Verification plan (what can be checked here)

- `./gradlew assembleDebug test` builds an APK and passes a JVM unit test for
  address normalisation (default, bare host, port, trailing slash).
- `aapt2 dump badging`/`apkanalyzer` on the built APK asserts: package name,
  version, `INTERNET` as the only permission, launcher intent, and the cleared
  `usesCleartextTraffic` flag.
- A short `android/README.md` documents the SDK install, the build command, the
  signing step and the sideload procedure.
