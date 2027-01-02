# The HQ app for Android

The board on your phone, and an alert when a chat on any of your computers waits for you.

| Need | Use |
|---|---|
| Your decisions, status per project, a message to HQ | this app |
| Read a chat, write in it, approve a command | the T3 Code app. "Open HQ chat" on the board goes there |
| Talk and draw | a computer. Android browsers cannot record the screen, so the link is hidden on a phone |

## Turn it on (once)
1. On the Mac mini, after this is merged: `python scripts/hq_board.py share all`. Until then the phone gets Talk and draw only.
2. On the phone: Tailscale on, signed in as you, and the T3 Code app installed and connected to your computers. Set Tailscale as always-on VPN if you want alerts all day.
3. Copy `hq-board.apk` to the phone, open it, and allow "install unknown apps" for the app you opened it with.
4. Open HQ. Say yes to notifications and to running in the background.

Close the board for other devices again: `python scripts/hq_board.py share`. Close everything: `unshare`.

## Alerts
You get one alert per wait, and it goes away when you have answered. Nothing else alerts you.

| Alert | A tap opens |
|---|---|
| "Surface needs a password or sign-in", with the chat's title | that chat in the T3 Code app |
| the same for an approval, an answer, or something only you can do | that chat in the T3 Code app |
| "HQ needs your decision" | the board in this app |

- It covers every chat on every computer that runs the keeper, not only the projects HQ knows. Questions between a chat and its helpers do not count: the chat answers those.
- **A password is typed only in T3 Code's private card.** This app and the board show which computer and which chat, never the question, and have no field for it.
- How fast: the phone asks every 15 minutes, and the other computers report a change within 5. So up to about 20 minutes, sometimes more when Android saves battery.
- A computer that was silent for 3 hours is left out. It could not take an answer anyway.
- No push service is used, so nothing passes through Google or another company. The price: no alert while Tailscale is off or the Mac mini sleeps. The next check catches up. Need it in seconds? Turn on alerts in the T3 Code app too. They go through T3's own relay, and you then hear some things twice.
- The lock screen shows the computer and what it needs, not the chat.
- To let it through at once: add **HQ** to the "always come through" list of your batching app. For Do Not Disturb: Settings, Modes, Do Not Disturb, Apps, add HQ.

How it knows: `scripts/waiting.py` asks T3 Code on each computer with a key that can only read, lasts 2 minutes and is given back at once. The other computers report on the branch `waiting/<computer>` of your private brain repo, next to the keeper's status. If one stops looking for an hour, the keeper says so and the health check tells you once.

## How it stays private
- It opens one address, over https, on your Tailscale network. No public page, no Funnel, no new account.
- `share all` lets in your Tailscale user only, on all your devices. Whoever holds your unlocked phone can answer HQ, and HQ has full access. So keep the screen lock on, and remove a lost phone in the Tailscale admin page.
- The address is put into the APK when it is built. It is not in this repo, and there is no password or token in the app.
- Android's own WebView shows the page. The app cannot read files, contacts or other apps.

## Build it
`ANDROID_HOME=<sdk> android/build.sh` writes `~/hq/android/hq-board.apk` in seconds, without Gradle. The signing key is made once in `~/hq/android`. Back it up: without it an update needs an uninstall first.
