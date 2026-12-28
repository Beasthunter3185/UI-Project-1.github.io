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
What the model learned is saved; the recording is not.

**Whose voice:** use your own, or one you have permission for. The model's terms ask for that, and it applies to the actor behind a
film or game character too. For a character, invent one: act it yourself, or describe it to a voice design model (below).

## A character from a description (later, on the laptop)
**Qwen3-TTS VoiceDesign** (Apache 2.0) makes a voice from words, such as "calm older man, dry humour, slight rasp". It needs
the laptop's NVIDIA card. The idea: let it speak one 15 second sample, give that sample to the voice lab, and from then on
the light model speaks with it. Not tried yet.

## Where things are
- Saved voices: `%LOCALAPPDATA%\AgentVoice\voices\<name>\`, with `voice.json` and, for a sample, `voice.safetensors`.
- The built-in voices have licenses of their own: https://huggingface.co/kyutai/tts-voices
- Code: `voice_lab/`. The page answers only on this PC. Nothing in the dashboard uses the voice yet (`docs/live-assistant.md`).
