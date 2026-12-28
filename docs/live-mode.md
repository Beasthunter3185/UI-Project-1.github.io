# Plan: live mode and the phone app

Asked for by the operator on 2026-12-28. **Steps 11 and 13 are built** (`docs/voice.md`); 14 see below. It covers steps 11, 13 and 14 of `docs/live-assistant.md`.

**The aim:** you open an app on the phone, tap an orb and talk. The butler answers aloud, stops when you interrupt, and the orb moves
with the real sound of both of you. On the PCs you type, and he can read the answers aloud there too.

## What was measured (2026-12-28)
| | Result |
|---|---|
| Laptop, large Qwen voice | first sound 0.23 to 0.24 s, 1.4 to 2.1 times faster than speaking, no gaps |
| The same with `gemma4:12b` loaded | no slower |
| Main PC, Pocket TTS | first sound 0.1 s, but it flattens the character |
| Cloud reviews in earlier runs | 2.3 and 4.7 s for an answer |

**The ears, on 4 processor cores of a cloud machine, with 8 sentences of a computer voice:**

| Model | One sentence of 1 to 4 s takes | Silence and noise |
|---|---|---|
| **Parakeet v3** | 0.06 to 0.17 s | stays silent |
| Whisper small.en | 0.19 to 0.54 s | writes something |
| Whisper base.en | 0.08 to 0.29 s | writes something |

All three got the sentences right except "add", which they wrote as "ad". The Whisper files were adapted by that machine to need less processor time, so
elsewhere they may be slower. With the pause of 0.6 s that ends a sentence, the words were there 0.25 to 0.57 s after the sound ended.

**Still open:** the card showed 7.1 GB in use with gemma loaded and 7.3 GB without it. So gemma was probably not on the NVIDIA card at that
moment; it may have been moved out, or run on the laptop's other graphics chip. The voice is fine either way, but reviews could be slow. Step 11 measures
gemma's speed with and without the voice, also while both work.

## The parts
```
 PHONE (app or browser)          VM (always on)                    YOUR PCs
 microphone, orb, speaker        coordinator + voice relay
        |                               |
        |-- 1. your voice ------------->|-- 2. passed on ----------> main PC: ears (speech to text)
        |                               |<- 3. your words -----------|
        |<- 4. words on the screen -----|
        |                               |-- 5. Ask, as when typed -> free cloud model or a PC
        |                               |<- 6. the answer -----------|
        |                               |-- 7. one sentence at a time > laptop: butler (Qwen)
        |<- 9. sound, orb moves --------|<- 8. sound in small pieces |
```

| Part | Where | What it is |
|---|---|---|
| **Relay** | the coordinator on the VM | passes sound between one phone and one PC, in memory only. Never stored, never logged |
| **Mouth** | the laptop, beside the worker | Qwen with your saved voice. Backup: Pocket TTS on the main PC, then text only |
| **Ears** | the main PC, on the processor | Parakeet v3 (CC-BY-4.0, 25 languages). Chosen after the measurement below |
| **Head** | as today | the assistant of the Ask tab, with its rules, its chats and its model list |
| **App** | the phone | microphone, speaker, orb. No conversations, no sound, no code |

How they connect:
- **PCs connect outward only**, with the token they already have, as the worker does. No port is opened on a PC. Ears and mouth are switched on
  in the worker's window on that PC, each with its own switch, and run in a Python environment of their own.
- **The phone reaches the VM through Tailscale**, at the dashboard's `https` address. To start talking it gets a ticket that works once and for 30 seconds.
- **A talk is a chat.** What you said and what he answered appear in the Ask tab, under the same rules: what comes from a private repo is read
  only by models on your PCs.
- One talk at a time. If no PC can listen or speak, the app says which one is missing.

## How long you wait
| After you stop talking | About |
|---|---|
| noticing that you are done | 0.6 s |
| turning speech into words | under 0.2 s (measured, see above) |
| thinking | 1 to 5 s |
| the voice and the way back | 0.4 s |

So **2 to 6 seconds, mostly thinking**. ChatGPT's live mode is quicker, because one large model hears and speaks by itself. What helps: a small, quick
model first; speaking the first sentence while the rest is still being written; and a short "One moment." when it takes longer than 2 seconds.

## Live mode
**The orb** shows what is really happening. Its pulse follows the loudness of the sound itself, never a made-up animation.

| State | Orb |
|---|---|
| listening | blue, swells with your voice |
| thinking | slow turning ring |
| speaking | gold, pulses with his voice |
| needs your permission | red ring that stands still, with a button |
| paused | small and grey: the microphone is off |

Your words and his appear below it as text; code and long lists are shown, not read aloud. With reduced motion on, only the brightness changes.

**It starts only when you tap.** There is no wake word, so it never listens on its own. **It ends** when:

| What happens | Then |
|---|---|
| you tap **End**, in the app or in the notification | off |
| you say "goodbye" or "stop listening" | he says goodbye, off |
| nobody speaks for 60 seconds | paused; one tap goes on |
| a phone call comes in, or another app needs the sound | paused |
| headphones are unplugged | paused, so that he does not suddenly speak out loud |
| the screen is locked | goes on, with a notification (a setting) |
| the battery is below 15 % | off |
| the connection is lost for 15 seconds | off |
| 30 minutes have passed | he asks whether to go on |

**Interrupting:** he stops as soon as you talk. The phone removes his own voice from the microphone; if that is not good enough on your phone,
the app listens only when he is silent, and a tap interrupts him.

**Talking never allows anything.** "Yes" in the room could come from a video. He says what he needs, the orb turns red, and you press.

## The phone app
A small native Android app called **Butler** (`apps/phone`, plain Java without libraries), because a web page stops hearing you when the
screen locks or you switch to another app. Android 10 or newer.

- **In the app:** the orb, what was said, Pause, End, and settings (address, go on when the screen is locked, interrupt by talking).
- **Not in the app:** plans, approvals, permissions, settings of the coordinator. **Open the dashboard** shows those in Chrome, where your passkey works.
- **On the phone** there is only the app and its settings. It has no key and needs no pairing: Tailscale tells the coordinator who you are, as for
  Chrome on the same phone. If the phone is lost, remove it in Tailscale's list of machines; that shuts out the app and Chrome together.
- **Android asks** for the microphone and notifications. The app may also use the network, keep the processor awake and hold a talk in the background;
  Android does not ask for those. No files, contacts or location.

**Build it on the main PC** (needs Java 17 or newer; the first time it loads Android's build tools from Google, whose licence you accept with this):
```
python apps\phone\build.py
```
This makes `dist\Butler.apk`. On the first build it also makes a signing key in `%LOCALAPPDATA%\CommandCenterPhoneKey`. **Keep a copy of that folder**:
without it an update cannot be installed over the old app; you would have to remove the app first.

**Install it**, one of two ways:
- By cable: `winget install Google.PlatformTools`, switch on USB debugging on the phone (tap the build number seven times under Settings, About phone; then
  Developer options), and run `python apps\phone\build.py --install`.
- By hand: copy the file to the phone, open it, and allow that app to install unknown apps. Google is adding steps for apps from developers it has not
  verified, in more and more countries. If Android refuses, use the cable.

Then open Butler, enter the dashboard's address as in Chrome (`https://...`), and tap the orb. Tailscale has to be on.

## Steps
| Step | What you get | Size | You test |
|---|---|---|---|
| 11 | **He speaks.** Relay, mouth on the laptop, a speaker button in Ask on phone and PCs | medium | type a question, hear the butler |
| 12 | He knows your repos and folders (`docs/live-assistant.md`) | medium | "What repositories do I have?" |
| 13 | **Live mode in the phone's browser.** Ears, orb, interrupting, all ways to end it except those that need the app | large | talk with the screen on |
| 14 | **The app.** (built, to be tried on a phone) The same with the screen locked, a notification, calls and headphones | large | talk with the phone in your pocket |

The app comes after the browser version on purpose: relay, ears, mouth and orb are the same, so problems show up before an app is involved, and the
browser version stays as a backup.

## For whoever builds it
- Relay: `coordinator/voice_relay.py`, WebSocket (needs the `websockets` package). The dashboard carries it (`dashboard/tunnel.py`), because Serve
  passes on only to 127.0.0.1. The coordinator is also reachable directly, so it does **not** trust
  `Tailscale-User-Login`: only the one-time ticket counts, which the signed-in dashboard hands out.
- PC side: `WebSocket /voice/link` with the paired PC's token; `node_id` where `auth._claimed_node` reads it. What a PC can do is known from its open connections.
- Sound: 16-bit mono, 24 kHz down, 16 kHz up, pieces of at most 0.2 s, small bounded queues; a slow phone drops the talk, never fills memory.
- Ears and mouth never see a chat's history, only the current sentence. `voice_lab.qwen_engine` is reused; torch stays out of coordinator and worker.
- **The coordinator leads the talk** (`coordinator/live_talk.py`): states, pauses, interrupting, goodbye. A device gives sound, plays sound and shows the state it is told,
  so the browser and the app behave the same. What was said is stored like typed text (`assistant_chats.say`). It can never press a card.
- App: foreground service of type `microphone`, started while the app is visible; `VOICE_COMMUNICATION` source with echo cancelling.

## Decisions for you (default first)
| Question | Default | Other choice |
|---|---|---|
| Order | 11, 12, 13, 14 | 11, 13, 14, 12: talking sooner, but he knows less |
| Screen locked | live mode goes on | it pauses |
| Ears | main PC | on the phone itself: works without the main PC, may understand less |
| Laptop off | Pocket TTS on the main PC speaks | text only |
| His manner | short and dry, facts always plain | neutral |

## Risks
- **Thinking time** decides whether it feels alive. If the free models are too slow, a small model on a PC answers simple questions.
- **Two PCs must be on** for the full experience: the laptop to speak, the main PC to listen.
- **Echo** differs between phones and can only be tried on yours.
- **Battery and data:** sound without compression is about 3 MB a minute while he speaks. Compression can follow.
