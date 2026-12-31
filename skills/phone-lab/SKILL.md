---
name: phone-lab
description: Install, open, tap, test and record apps on Marek's test phones without his hands. Use for any work on a real iPhone or Android phone, a simulator or an emulator, and before asking him to touch a phone.
---

# Phone lab

Marek should not have to touch a phone. Ask him only for the things in "Needs his hands".
Use test phones only. Never use his daily phone. The list of phones is in `~/hq/phones.json` on the Mac mini.

## 1. Pick the lightest device that proves it
Unit test, then simulator or emulator, then real phone. Use a real phone only for blocking, permissions, alarms, sensors, speed or a release check.
Boot one simulator at a time and shut it down after.

## 2. Take the phone
On the computer it is plugged into:
`python3 ~/mms-ai-stack/scripts/phone_lock.py take PHONE THREAD_ID 45`
Busy: do other work, then try again. Do not share a phone. Take it again for more time. Always `free` it at the end.

## 3. Drive it
- **Android:** T3 Code's device tools (`device_list`, `device_open`), then the `agent-device` command they return.
  Keep the screen on while it is plugged in: `adb shell svc power stayon usb`. Install: `adb install -r app.apk`.
  Android permissions that adb can grant, grant with adb.
- **iPhone, simulator:** the same device tools.
- **iPhone, real:** build and install with `xcodebuild` and `xcrun devicectl device install app --device ID app`. Open with
  `xcrun devicectl device process launch`. Drive it with `agent-device` or an XCUITest.
- Find a control by its label or id, not by position. Read the screen as text. Take a picture only to check the look.
- Put steps you repeat in a script in the project. Add the route to the app map (app-map skill).

## 4. Give it back
Close the app, undo test settings, stop recordings and the test runner, shut down the simulator, and `free` the phone.
Do not wipe a phone, remove apps you did not install, change its account or read personal data.

## Needs his hands
Unlock after a restart, "Trust this computer", Developer Mode, a fingerprint or face, a store sign-in, a cable.
Ask once, for all of them together, with needs-you. Do everything else first.
