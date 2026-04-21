# Session Chat Log — 2026-04-08

This file records the engineering history from the Instagram native-app debugging and implementation session conducted in this chat.

## Session Context

- Primary live repo used during implementation: `/path/to/project`
- Secondary/stale path also present during the session: `/path/to/alternate-project-copy`
- Main workstream: build and harden a separate Instagram-native pipeline using Android Emulator + Appium, without removing the existing web/Playwright Instagram workflow.

## Chronological Transcript Summary

### 0. Later verified repair pass in `/path/to/alternate-project-copy`

After the earlier work, the user reported that the same native Instagram issue still persisted: reels opened, but the intended comment -> profile -> DM retrieval workflow was still unreliable. A later repair pass was done directly in `/path/to/alternate-project-copy`, and this pass finally produced a live end-to-end verified run.

Key findings from this later pass:

- the real live repo path for the working run needed to be normalized into `/path/to/alternate-project-copy`
- the comment stage was not the only blocker; the controller state machine still had contradictory behavior
- `follow_creator_from_profile()` was incorrectly treating `Following` as `Follow` because of substring matching, which opened Instagram's relationship sheet and blocked the later `Message` tap
- the profile `Message` helper itself was not broken; isolated ADB probes on the same creator profile proved it could open the DM thread and confirm the thread surface
- the remaining creator-profile -> DM failure was caused by Appium interference during the handoff, not by the ADB helper logic itself
- the vault was still preserving an old placeholder note even after successful native retrieval because of URL-based dedup

Code changes from this later pass:

- synced the active repo into `/path/to/alternate-project-copy`
- hardened ADB command execution and comment typing fallback
- added ADB keyevent typing fallback for native comment entry
- added exact follow-state handling so `Follow` no longer collides with `Following`
- added creator-profile relationship-sheet detection and dismissal
- improved native `Message` button discovery and direct ADB tapping
- moved the profile -> `Message` -> DM handoff back to a pure ADB controller after the creator profile is stabilized
- promoted the DM card title into `RawContent.title`
- added partial-analysis salvage in `AnalysisEngine`
- added placeholder-note replacement in `VaultManager.save_note()`

Live verification result from the successful final run:

- reel opened in emulator
- comment keyword `YOUTUBE` was posted
- creator profile `sayed.developer` opened
- creator profile `Message` button was found and tapped at `(723, 947)`
- DM thread opened and was verified
- DM payload was harvested
- direct link was recovered from the DM thread:
  - `https://youtu.be/WgqqoSkC0bw?si=ZmlU0VsWauXnntJO`
- linked content was studied
- the stale placeholder markdown file in the SigNal vault was overwritten with the successful native result

This later pass is the first one in the session that fully verified the intended strict native flow on a real reel, rather than stopping at partial controller fixes or isolated helper tests.

### 1. Initial failure analysis

User provided a full terminal log from a Playwright/web-based Instagram run and asked for:

- a codebase-wide analysis
- reference to the changelog
- diagnosis of why DM-native influencer UI was not working on web/mobile-web
- feasibility of using a native mobile app through an emulator on macOS

Assistant response summary:

- diagnosed the original `500` as shutdown side effect from `Ctrl-C`, not the root cause
- identified a concrete existing issue in the web pipeline: DM thread-open detection was too strict and often required a composer field
- concluded that native-only DM cards/buttons would eventually exceed Playwright/mobile-web limits
- recommended Android Emulator + Appium as the realistic native-app path on macOS
- rejected the idea of building a custom emulator, but confirmed using Android Studio emulator + native Instagram app was viable

### 2. Request to implement a separate Instagram-native pipeline

User requested:

- do not remove the current workflow
- create a new entire Instagram pipeline
- separate Instagram in the GUI from all other sources
- use the emulator approach
- produce a precise implementation plan

Assistant response summary:

- implemented a parallel Instagram-native pipeline
- added native modules, orchestrator entrypoints, GUI/API wiring, native config, and docs
- kept the original workflow intact
- chose Android Emulator + Appium rather than a custom emulator
- documented the implementation plan and required local machine setup

### 3. Confirmation that emulator is being used

User asked whether the new path was using an emulator and asked for the next hardening pass.

Assistant response summary:

- confirmed the stack was emulator-first
- hardened the native pipeline further
- added stronger selector handling, dialog dismissal, inbox/thread handling, CTA tapping, browser handoff detection, screenshot capture, and native-surface harvesting
- wired native-captured links back into the normal SigNal analysis pipeline

### 4. Request to complete setup end-to-end

User asked for the setup steps to be completed fully.

Assistant response summary:

- stood up the emulator/Appium/Instagram native environment
- configured the project for it
- fixed stack status reporting
- confirmed Instagram installation and login on emulator
- confirmed Appium session creation
- noted one remaining behavioral issue in DM-harvest heuristics

### 5. DM-stage behavioral hardening request

User said the missing part was:

- follow the account first
- cross-match creator profile and DM thread
- open DM
- click buttons inside DM
- retrieve the resulting resource link
- read the resulting Notion/YouTube/blog/GitHub content and generate a deep markdown analysis

Assistant response summary:

- hardened the native DM progression loop
- fixed keyword extraction and CTA prioritization
- validated the `yury.ai` thread flow shown by the user
- implemented acceptance of message requests
- progressed CTA chains to Instagram BrowserLite
- copied the final external resource URL from the native app

### 6. Screenshot-based DM issue report

User showed a screenshot where the native thread contained:

- a message-request banner
- a CTA button (`Send me the link`)
- a pending accept flow

User said the agent stopped there and called the current behavior stupid.

Assistant response summary:

- inspected the native DM UI
- added request-accept handling and CTA progression logic
- fixed false already-following detection
- verified on the live `yury.ai` thread that the native flow could accept the request, progress CTA buttons, and reach a real BrowserLite URL

### 7. Demo run stall on reel stage

User later reported a fresh demo run where:

- the emulator opened the reel
- nothing else visibly happened
- they interrupted after waiting a long time
- the stack trace showed `CancelledError` inside `submit_comment`

Assistant response summary:

- determined that the run had not reached the DM stage at all
- found that the native run was still stuck inside comment submission when the user interrupted it
- added:
  - step-level native logging
  - bounded comment-stage timeout
  - active DM polling instead of a blind long wait
  - follow-before-comment preflight
  - debug-surface capture when the comment stage stalls
- added config knobs for these behaviors

### 8. Native reel comment-opening issue persists

User then reported that the same problem still persisted:

- reel opens in emulator
- comment section does not open
- the rest of the workflow therefore cannot proceed

Assistant investigation summary:

- verified that the reel activity was indeed open in native Instagram:
  - `com.instagram.android/com.instagram.urlhandlers.clips.ClipsUrlHandlerActivity`
- determined that the current code still depended on a narrow set of accessible comment entry IDs
- attempted live Appium inspection
- found that some native reel surfaces were unstable enough for page-source / UiAutomator2 proxying to hang or fail
- concluded the comment-opening logic needed non-selector fallback behavior

### 9. Latest controller hardening for reel comments

Assistant then implemented another hardening pass:

- broadened reel detection so lack of comment IDs does not imply “not on a reel”
- broadened comment-sheet detection with visible text hints
- broadened comment-entry search across labels and resource-id terms
- added coordinate-based fallback taps for likely comment-entry hotspots on native reels
- loosened profile-opening preconditions so the pipeline can continue even when reel chrome is not fully exposed to selectors

### 10. Latest user status

User reported that the same problem still persists.

Current status at the end of this chat:

- the emulator-based Instagram-native pipeline exists
- the original web pipeline remains intact
- multiple rounds of DM/native hardening have been applied
- the current unresolved blocker is still the reel comment-opening stage on at least some native reel surfaces
- this means the full intended end-to-end workflow is not yet reliably complete for the user’s latest demo run

## Files Changed During This Session

The session involved changes across the live Desktop repo, especially in:

- `nemoclaw/agents/instagram_native.py`
- `nemoclaw/orchestrator.py`
- `signal_gui.py`
- `signal_cli.py`
- `config.yaml`
- `CHANGELOG.md`
- `INSTAGRAM_NATIVE_IMPLEMENTATION.md`
- GUI files for the separated Instagram/native experience

## Key Technical Themes From This Chat

- Keep the original Instagram/web workflow untouched.
- Build a separate native Instagram automation path around Android Emulator + Appium.
- Use native DM-thread automation for message requests, CTA buttons, and BrowserLite link recovery.
- Feed recovered external links back into the normal SigNal extraction and analysis pipeline.
- Prefer deterministic native automation primitives where possible.
- Add progressive fallbacks when Instagram’s native reels surface does not expose stable selectors.
- Be explicit about what is verified versus what remains unresolved.

## Current Unresolved Issue

The latest unresolved issue from the chat is:

- The native controller can open the reel in the emulator, but opening the comment section still does not reliably progress on the user’s current demo run.

This is the blocker currently preventing the rest of the intended native follow -> comment -> DM -> CTA -> external-resource-analysis pipeline from executing reliably every time.

## Later Follow-Up In The Same Session

After the earlier stalled state, another debugging pass reviewed the live `instagram_native.py` changes and found a more specific controller-level cause:

- the Appium relaunch bug had already been fixed in code
- the remaining freeze point was that the reel comment path still allowed Appium selector/page-source calls to run too early on the live Reels surface
- on Instagram Clips, UiAutomator2 can stall before the raw ADB fallback gets a chance to finish opening the comment sheet

Additional changes were then applied:

- added bounded Appium helper calls so selector and page-source reads fail fast instead of silently stalling the workflow
- added `appium_call_timeout_seconds` to native config
- changed the ADB-first reel comment opener to complete a wider tap sweep before relying on Appium verification
- expanded ADB composer focus points for native comment typing
- added a second ADB comment open/type attempt inside `submit_comment_via_adb()`
- reloaded the reel explicitly after follow preflight so the comment stage starts from a fresh Clips surface

Verification completed for this later pass:

- Python compile check passed
- existing lightweight tests passed

Limitation during this follow-up:

- no Android device/emulator was attached to `adb` from the current workspace session at the time of validation, so the final fix was verified statically and by test/compile only, not by a live emulator extraction run inside this session
