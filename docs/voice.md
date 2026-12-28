# The assistant's voice

The voice model is **Pocket TTS** by Kyutai (code under the MIT license). It runs on the processor, so the graphics
card stays free for the coding models and it does not matter that the main PC has an AMD card. It can copy a voice from
a short sample. Nothing you type or record leaves the PC.

The **voice lab** is where you choose and tune it. It is a page on your own PC, separate from the dashboard.

## Set it up (once, on the main PC)
You need Python 3.10 to 3.14. In PowerShell, in your copy of this project:
```
python -m venv "$env:LOCALAPPDATA\AgentVoice\env"
& "$env:LOCALAPPDATA\AgentVoice\env\Scripts\python.exe" -m pip install -r voice_lab\requirements.txt
& "$env:LOCALAPPDATA\AgentVoice\env\Scripts\python.exe" -m voice_lab
```
Next time only the last line is needed. The first start downloads the model from Hugging Face. Ctrl+C ends it.

## Tune it
| Slider | What it does | Start with |
|---|---|---|
| Liveliness | low is steady, high has more feeling but may slip or skip words | 0.3 |
| Care | more passes per moment; can sound cleaner, always slower | 1 |
| Pitch and speed | deeper and slower, or higher and faster, together | 1 |
| Effect | radio or robot, for flavour | none |

After **Speak** the page says how long the first sound took and how much faster than speech the model is. For live talking,
the first sound should come in under about half a second, and the model must be clearly faster than speaking.

## Your own voice
The larger download, which can learn a voice, needs one step first:
1. Make a free account on huggingface.co, open https://huggingface.co/kyutai/pocket-tts and accept the terms.
2. Make a **read** token there (Settings, Access Tokens), then run this and paste the token when it asks:
   ```
   & "$env:LOCALAPPDATA\AgentVoice\env\Scripts\hf.exe" auth login
   ```
   Paste it only there, never into a chat.
3. Start the lab again.

Record 10 to 20 seconds, one person, no music or noise. The voice also copies the mood and the room of the sample.
What the model learned is saved; the recording is not (for Qwen, see below).

**Whose voice:** use your own, or one you have permission for. The model's terms ask for that, and it applies to the actor behind a
film or game character too. For a character, invent one: act it yourself, or describe it to a voice design model (below).

## A character from a description
**Qwen3-TTS VoiceDesign** (Apache 2.0) makes a voice from words, such as "calm older man, dry humour, slight rasp". One good
clip of 10 to 15 seconds is enough. Pocket TTS copies the sound of such a clip but flattens its acting; the larger voice keeps more.

## The larger voice (a PC with an NVIDIA card, such as the laptop)
**Qwen3-TTS** (Apache 2.0) through `faster-qwen3-tts` (MIT). It has no voices of its own and always speaks like your sample. It
needs the sample's words, **exactly** as spoken. Set it up once, in PowerShell, in your copy of this project:
```
python -m venv "$env:LOCALAPPDATA\AgentVoice\qwen"
$py = "$env:LOCALAPPDATA\AgentVoice\qwen\Scripts\python.exe"
& $py -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128
& $py -m pip install -r voice_lab\requirements-qwen.txt
```
Measure it, with your clip and its words. The line with the result says whether it is fast enough for live talking:
```
& $py -m voice_lab.speed "$env:USERPROFILE\Downloads\butler-1.wav" "Good evening. I had a look at ..."
```
Then open the page: `& $py -m voice_lab --model qwen`. `--size small` and `--model qwen-small` use the smaller model, which needs
less graphics memory. A message that SoX could not be found is harmless.

What is saved for a Qwen voice includes a compressed copy of the sample's sound and its words, because the acting is lost without them.
So treat that folder like the recording. Each saved voice belongs to the model it was made with.

## Where things are
- Saved voices: `%LOCALAPPDATA%\AgentVoice\voices\<name>\`, with `voice.json` and, for a sample, `voice.safetensors`.
- The built-in voices have licenses of their own: https://huggingface.co/kyutai/tts-voices
- Code: `voice_lab/`. The page answers only on this PC.

## He reads answers aloud (step 11)
1. Update the coordinator, the dashboard and the worker app. The coordinator needs one new package:
   `pip install -r coordinator/requirements.txt`, with the Python that runs it. Nothing changes in Tailscale.
2. On the PC with the voice, open **Agent Worker**, step 7, and choose the voice. Wait for **Ready to speak**; close the voice lab first,
   because two loaded models do not fit on the card.
3. In the dashboard, tab **Ask**: **Read aloud** under an answer, or tick **Read new answers aloud**. This works on every device.

- Several PCs may have a voice switched on. The best model speaks (large Qwen, small Qwen, Pocket TTS); if it fails or is off, the next one.
- Code, long lists, ids and addresses stay on the screen. After about 1,500 characters he says that the rest is on the screen.
- The voice keeps its graphics memory (large Qwen: about 6 GB) while it is switched on. The worker does not take that for a game.
- **Is the coding model slower beside the voice?** Close the voice in Agent Worker, then:
  `& $py -m voice_lab.together gemma4:12b --voice butler`. It measures the model alone, with the voice loaded, and while it speaks.

## Talking with him (step 13)
**Set up the ears once**, on the main PC, in PowerShell, in your copy of this project:
```
python -m venv "$env:LOCALAPPDATA\AgentVoice\ears"
& "$env:LOCALAPPDATA\AgentVoice\ears\Scripts\python.exe" -m pip install -r voice_lab\requirements-ears.txt
```
Then tick **Listen on this PC** in Agent Worker, step 7. The first time it downloads about 670 MB. It uses the processor and about 1 GB of memory.

**On the phone**, open the dashboard at its `https` address, tab **Ask**, and tap **Talk**. Allow the microphone when the browser asks. Talk in English,
German or one of 23 other European languages.

- **Tap the orb** to interrupt him, or to go on after a pause. **End** ends it; so does saying only "goodbye" or "stop listening".
- He pauses after a minute of silence, after half an hour, when a call or another app takes the microphone, when headphones are unplugged, and when the
  page goes into the background (a browser cannot listen there; the app can). It ends below 15 % battery, after 15 seconds without a connection, and
  when another device starts.
- **If he interrupts himself**, the phone does not remove his voice well enough from the microphone: turn off "I may interrupt him by talking". Then he
  hears you only when he is silent, and a tap interrupts him.
- Red ring: something needs your hand. The card stands below the orb. Saying "yes" never presses it.
- The talk is an ordinary chat in the Ask tab. Sound is never stored.
- **Talk** is shown only on devices with a touch screen and no mouse, and only while a PC listens.

**How it works.** `coordinator/voice_relay.py` passes sound from the PC to the page, in memory only. The PC connects outward to
`/voice/link/{node_id}` with its own token (`worker_app/voice.py`); the voice program behind it (`voice_lab/mouth.py`) gets one sentence at a time through a
pipe, and neither a token nor an address. The page connects to `/live` at the dashboard, which checks your account and passes the connection
on (`dashboard/tunnel.py`). The relay wants a ticket as well: it works once, for 30 seconds, and only the signed-in page gets one. The page can only
name an answer to be read; it cannot send text to speak. One device at a time: a newer one takes over.
