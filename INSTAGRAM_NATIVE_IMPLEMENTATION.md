# Instagram Native Implementation Plan

This document describes the separate native-app Instagram pipeline added to SigNal.
It preserves the current Playwright/web workflow and adds a second path for
native-only DM cards, buttons, and template messages.

## Why A Separate Pipeline Exists

The current codebase already documents the limitation:

- Desktop web can open the reel, follow, and comment successfully.
- Desktop and mobile web can still miss DM cards/buttons that only render in the
  native Instagram app.
- Playwright mobile emulation is still web, not the native app.

That is why the new implementation uses:

1. Android Emulator
2. Appium
3. UiAutomator2
4. Instagram Android app

## Chosen Stack

Primary stack:

- Android Emulator
- Appium server
- UiAutomator2 driver
- `Appium-Python-Client`

Default runtime in this repo:

- Android emulator first
- real Android device optional later

Why this stack:

- It is the most practical native-app automation route on macOS.
- It fits this repo's Python architecture.
- It allows deterministic tool primitives instead of requiring a pure vision-only agent.

Relevant repositories:

- Appium: https://github.com/appium/appium
- Appium Python Client: https://github.com/appium/python-client
- Maestro: https://github.com/mobile-dev-inc/Maestro

Relevant official docs:

- Android Emulator overview: https://developer.android.com/studio/run/emulator
- Install APKs/files on Android Emulator: https://developer.android.com/studio/run/emulator-install-add-files
- Appium quickstart: https://appium.io/docs/en/2.3/quickstart/
- Appium driver ecosystem: https://appium.io/docs/en/2.17/ecosystem/drivers/
- Maestro overview: https://docs.maestro.dev/get-started/what-is-maestro
- Apple Simulator limitation background: https://developer.apple.com/library/archive/documentation/IDEs/Conceptual/iOS_Simulator_Guide/InteractingwiththeiOSSimulator/InteractingwiththeiOSSimulator.html

## Why Android, Not iOS Simulator

The implementation intentionally targets Android first.

- Android Emulator is the practical native-app path on macOS.
- Instagram for iOS Simulator is not a realistic foundation because Simulator is
  not a full App Store-device replacement.
- A real iPhone could be automated later with Appium/XCUITest, but it is a
  heavier path than Android for this repo.

## What Was Added To This Repo

New native automation module:

- `nemoclaw/agents/instagram_native.py`

This module adds:

- Android/Appium readiness inspection
- Android emulator boot orchestration
- Appium server boot orchestration
- Appium Android controller primitives
- Separate `InstagramNativeAgent`

New orchestrator entrypoints:

- `NemoClawOrchestrator.get_instagram_native_status()`
- `NemoClawOrchestrator.extract_instagram_native()`

New GUI/API surface:

- `GET /api/instagram/native/status`
- `POST /api/instagram/native/extract`
- Dedicated Instagram page in the GUI
- Separate non-Instagram extract page for YouTube/blog/docs/repos/papers

New CLI command:

- `python signal_cli.py instagram-native --status`
- `python signal_cli.py instagram-native --url <reel-url>`

## Native Pipeline Flow

The new native flow is:

1. Inspect Android/Appium readiness.
2. Ensure an Android device is available.
3. Start the emulator if none is connected and `use_emulator: true`.
4. Ensure Appium server is reachable.
5. Use the reel URL as a deep link into the Instagram Android app.
6. Reuse lightweight caption preflight to get caption + creator context.
7. Attempt follow/comment in the native UI.
8. Open the creator profile directly from the reel.
9. Open the creator's DM thread from the native `Message` button.
10. Cross-check the thread surface against the creator handle/thread header.
11. Harvest the DM thread's message text, CTA cards, and structured URLs.
12. Tap the most recent CTA button in native UI.
13. Confirm Instagram's native "You're leaving messaging" sheet when it appears.
14. Copy the exact outbound URL from Instagram's in-app browser menu.
15. Harvest native browser/webview text plus screenshots.
16. Follow native-captured URLs through the existing SigNal extraction flow.
17. Feed the result back into SigNal analysis and vault export.

## Current Scope

This implementation is intentionally split into two layers.

Layer 1, now in repo:

- native stack inspection
- emulator/appium bootstrap
- native Instagram app session bootstrap
- native reel deep-link entry
- native DM harvesting scaffold
- separate GUI/API/CLI path
- native CTA handoff detection
- native-captured link follow-through into the existing extraction pipeline

Layer 2, next hardening pass:

- screenshot capture + OCR fallback when page source has no URL
- replay logs / screenshots for difficult influencer flows

## Local Setup Required

The repo now knows how to use the native stack, but your machine still needs the
external mobile tooling installed.

Recommended setup sequence:

1. Install Android Studio.
2. Install Android SDK components:
   - `platform-tools`
   - `emulator`
   - one recent Android platform
   - one Google Play system image
3. Create an AVD, for example `Pixel_8_API_34`.
4. Install Appium globally:
   - `npm install -g appium`
5. Install UiAutomator2 driver:
   - `appium driver install uiautomator2`
6. Install or sideload Instagram on the emulator.
7. Log in once on the emulator using the ghost account.
8. Enable `instagram_native.enabled: true` in `config.yaml`.

Example commands after Android Studio is installed:

```bash
sdkmanager "platform-tools" "emulator" "platforms;android-34" "system-images;android-34;google_apis_playstore;arm64-v8a"
avdmanager create avd -n Pixel_8_API_34 -k "system-images;android-34;google_apis_playstore;arm64-v8a" --device "pixel_8"
npm install -g appium
appium driver install uiautomator2
```

## Config Keys

`config.yaml` now includes an `instagram_native:` section with:

- `enabled`
- `strategy`
- `use_emulator`
- `avd_name`
- `android_sdk_root`
- `adb_path`
- `emulator_path`
- `appium_path`
- `appium_server_url`
- `package_name`
- `app_activity`
- `default_keyword`
- `attempt_follow`
- `attempt_comment`
- `dm_wait_interval_seconds`
- `quick_reply_passes`
- `thread_scroll_rounds`
- `ui_settle_timeout_seconds`
- `thread_progression_rounds`
- `thread_progression_wait_seconds`
- `cta_tap_limit`
- `external_handoff_timeout_seconds`
- `follow_native_links`
- `max_link_studies`
- `post_open_wait_seconds`
- `boot_timeout_seconds`
- `emulator_launch_args`

## Recommended Operating Model

For production use, the recommended order is:

1. Keep the current web pipeline for everything it already does well.
2. Use the native Instagram pipeline only for Instagram reels/posts that require
   native-only DM retrieval.
3. Once a CTA opens a real URL, continue using the existing SigNal extraction and
   analysis logic.

This keeps the app precise:

- web for normal web content
- native Android for Instagram native DM surfaces
- existing analysis/vault flow for the final knowledge output

## Current Verified Native Path

The native Android pipeline has been validated live on the emulator against a
real reel/DM flow:

1. Open reel in Instagram Android app
2. Post the exact gated keyword comment
3. Open creator profile from the reel
4. Open creator DM thread from the profile `Message` button
5. Accept DM message requests when the thread is still gated
6. Harvest structured DM message text and CTA cards
7. Progress through multi-step DM CTA flows such as `Send me the link` -> `try`
8. Click through Instagram's native external-link confirmation when a CTA opens a browser surface
9. Land in Instagram BrowserLite
10. Use the browser menu's `Copy link` action to recover the exact outbound URL
11. Feed that URL back into SigNal's normal extraction + analysis pipeline


## April 8 Native Polling Revision

- `follow_before_comment: true` makes the native controller open the creator profile and follow before returning to the reel comment stage.
- `comment_stage_timeout_seconds` bounds long Appium comment-entry stalls and captures a debug surface instead of hanging silently.
- `dm_poll_interval_seconds` replaces the blind post-comment sleep with active DM polling, so the agent keeps checking the thread and logging progress while it waits for the influencer reply.
- `reel_return_timeout_seconds` gives the controller a bounded back-navigation window after follow preflight.
