# Azure Speech for Home Assistant

A custom integration that connects Home Assistant's voice assistant to [Azure AI Speech](https://learn.microsoft.com/azure/ai-services/speech-service/). It provides:

- **Speech to text** (`stt.azure_speech`). Audio is streamed to Azure as it arrives from the voice satellite, so recognition starts before the speaker has finished.
- **Text to speech** (`tts.azure_speech`). Any Azure voice can be used, including multilingual and Dragon HD voices, and it can be made to speak the assistant's language.
- **Sensors** that show what the integration is doing and how much billable usage it has sent to Azure.

## Features

### Speech to text

- Uses the Azure [REST API for short audio](https://learn.microsoft.com/azure/ai-services/speech-service/rest-speech-to-text-short). Audio is sent with chunked transfer (a WAV header, then PCM chunks as they arrive) instead of waiting for the full recording.
- Accepts the audio format Home Assistant voice satellites send: WAV, 16 kHz, 16-bit, mono PCM.
- Supports 40 Azure locales. The configured default language is offered first. If the assistant asks for a language without a region (for example `hr`), it is mapped to the default language or to a matching locale.
- At most 60 seconds of audio per request, which is an Azure limit for this API. Longer audio is cut at 60 seconds and a warning is logged.
- **Free tier (F0) queueing.** F0 allows only one request at a time. While a request is running, a new one keeps receiving audio into a buffer and waits for its turn: at most 20 seconds, at most 2 waiting requests, and at most 30 seconds of buffered audio. Past those limits the request fails with `queue_timeout`, `queue_full` or `buffer_full`. On the paid tier (S0) requests run in parallel.
- **Retries.** A request is retried once after a network error, a 5xx response, a 429 that is not caused by quota, or an Azure `Error` status.
- **Key problems.** If Azure rejects the key (401/403), Home Assistant shows a re-authentication prompt. A 403 or 429 that reports an exhausted quota is reported as `quota` and doesn't trigger re-authentication.
- When nothing was recognized (silence or no match), the assistant pipeline reports "No text recognized".

### Text to speech

- **Any Azure voice, by full name**, for example `hr-HR-GabrijelaNeural`, `it-IT-IsabellaMultilingualNeural` or `de-DE-Seraphina:DragonHDLatestNeural`.
- **Forced language.** When the voice belongs to another language, the text is wrapped in `<lang xml:lang="…">`, so a multilingual voice speaks the assistant's language. This is the same as the "Language skill" option in Azure's demo.
- **Speaking styles.** You can set an optional style (such as `cheerful` or `calm`) and a style intensity. The settings list the styles the chosen voice supports.
- **Rate, pitch and volume.** Each can be changed in percent (sent to Azure as `<prosody>`).
- **Dragon HD voices** don't support styles or prosody, so these are left out for them; they accept an optional `temperature` instead.
- **Streamed audio.** The output is MP3 at 24 kHz, and it is passed to Home Assistant as it arrives from Azure.
- **Voice picker.** The assistant settings list the voices that can speak the selected language: native voices first, then multilingual ones. The list is loaded from Azure when the integration starts.
- **Per-call options.** `voice`, `style`, `style_degree`, `temperature`, `rate`, `pitch` and `volume` can be set for an individual call and override the integration's defaults. For `rate`, `pitch` and `volume`, a number is a change in percent (`10` means 10 % faster, higher or louder). Values Azure accepts can also be given as text: `+10%`, keywords such as `slow`, `x-fast`, `high` or `loud`, and for pitch also semitones (`+2st`) or hertz (`-20Hz`). An invalid value makes the call fail without sending anything to Azure.
- **Retries.** A failed request is retried once if the error is temporary and happens before any audio has arrived.

### Sensors

| Entity | What it shows |
| --- | --- |
| `sensor.azure_speech_status` | `idle`, `listening`, `queued` or `processing`. Attributes include active and queued requests, total and failed requests, and details of the last request: status, error, latency, queue wait, audio length, confidence, and whether it was cut at 60 s. Recognized text is never stored. |
| `sensor.azure_speech_audio_sent_to_azure` | Total seconds of audio sent to Azure for speech to text (`total_increasing`). Each attempt, including retries, is rounded up to a whole second, the way Azure bills. The `exact_seconds` attribute has the unrounded total. |
| `sensor.azure_speech_characters_sent_to_azure_tts` | Total characters sent to Azure text to speech, counted the way Azure bills them (see [Usage and billing](#usage-and-billing)). |

The two usage sensors keep their totals across restarts.

## Requirements

- A recent Home Assistant release. The integration uses Python 3.14 syntax, so it needs a Home Assistant version that runs on Python 3.14.
- An Azure **Speech** resource on the Free F0 or Standard S0 tier. You need its key and its region:
  1. In the [Azure portal](https://portal.azure.com), create a *Speech service* resource.
  2. Open the resource and go to **Keys and Endpoint**. Copy **Key 1** (or Key 2) and the **Location/Region** in short form, for example `westeurope`.

## Installation

The integration is installed manually; there is no HACS package.

1. Copy the folder `custom_components/azure_speech` from this repository into your Home Assistant configuration directory, so that you have `<config>/custom_components/azure_speech/manifest.json`. You can do this with the Samba share, the File editor / Studio Code Server add-ons, or SSH.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Azure Speech**.

## Configuration

### Initial setup

The setup form asks for:

| Field | Description |
| --- | --- |
| **Azure Speech key** | Key 1 or Key 2 of the Speech resource. |
| **Region** | The resource's location in short form, for example `westeurope` or `germanywestcentral`. |
| **Default language** | Locale for speech recognition and speech output, for example `hr-HR`. You can pick from the list or type another Azure locale. |
| **Resource tier** | **Free (F0)** or **Paid (S0)**. Choose the tier your Azure resource actually uses. F0 sends one request at a time and queues the others. |

The key, region and language are checked by sending Azure a quarter of a second of silence. The form reports an invalid key, an invalid region, an unsupported language, an exhausted quota or a connection problem.

### Options

Open **Settings → Devices & services → Azure Speech → Configure** to change:

| Option | Description |
| --- | --- |
| **Region**, **Default language**, **Resource tier** | Same as at setup. Changing the region or language checks the key again. |
| **Voice** | Default text-to-speech voice (default `hr-HR-GabrijelaNeural`). Pick one from the list or type any full Azure voice name. A voice from another language speaks the default language. |
| **Speaking style** | Optional, for example `cheerful`. The dropdown lists the styles of the saved voice, and you can also type a style. After changing the voice, save and open the settings again to see the new voice's styles. A style the voice doesn't have is refused. Dragon HD voices ignore it. |
| **Style intensity** | Optional, from 0.01 to 2 (default 1). |
| **Temperature (HD voices)** | Optional, from 0 to 1, and used only by Dragon HD voices. Lower values sound steadier and higher values more varied. |
| **Speaking rate** | Optional change in percent, from -50 (half speed) to 100 (double speed). Empty or 0 means normal. |
| **Pitch** | Optional change in percent, from -50 to 50. Empty or 0 means normal. |
| **Volume** | Optional change in percent, from -50 to 50. Empty or 0 means normal. |

Rate, pitch and volume are ignored by Dragon HD voices.

When you change the voice, its style, rate, pitch or volume, a short test sentence is synthesized, so an unusable voice or style is reported right away. This costs a few characters and isn't counted by the characters sensor. Saving the options reloads the integration.

If Azure later rejects the key (for example, after you regenerate it in the portal), Home Assistant shows a **re-authentication** prompt where you can enter the new key.

### Using it in a voice assistant

1. Go to **Settings → Voice assistants** and open your assistant (or create one).
2. Under **Speech-to-text**, choose **Azure Speech** and the language.
3. Under **Text-to-speech**, choose **Azure Speech**, then a language and a voice.

### Using text to speech in automations

```yaml
action: tts.speak
target:
  entity_id: tts.azure_speech
data:
  media_player_entity_id: media_player.living_room
  message: "Dobro jutro!"
  options:
    voice: it-IT-IsabellaMultilingualNeural
    style: cheerful
    style_degree: 1.5
    rate: 10
    pitch: "-2st"
```

Any option you leave out uses the default from the integration's options. Home Assistant caches TTS audio, so an identical message with the same options is played from the cache and isn't sent to Azure again.

## Usage and billing

Azure bills speech to text by "hours of audio sent to the service, billed in second increments", and text to speech by characters. Check the [Azure Speech pricing page](https://azure.microsoft.com/pricing/details/cognitive-services/speech-services/) for current free amounts and prices; F0 includes a monthly allowance of audio hours and Neural TTS characters.

- **Audio sent to Azure** rounds each attempt up to a whole second, so it may be slightly higher than what Azure bills. It doesn't count the key check in the setup form, or other apps that use the same Speech resource.
- **Characters sent to Azure TTS** counts all SSML markup except the `<speak>` and `<voice>` tags, so a `<lang>`, style or `<prosody>` wrapper is counted (a `<prosody>` element adds about 30–60 characters per request). Chinese characters count twice. Only successful requests are counted, and answers played from Home Assistant's TTS cache are not.

To track monthly usage, create a **Utility Meter** helper (**Settings → Devices & services → Helpers → Create helper → Utility Meter**) with one of the usage sensors as its input and a **monthly** meter reset cycle.

## Troubleshooting

- `sensor.azure_speech_status` shows the error code of the last request in `last_error`:

  | Code | Meaning |
  | --- | --- |
  | `auth` | Azure rejected the key; re-authentication was started. |
  | `quota` | The Speech resource's quota is used up. |
  | `rate_limited` | Azure answered 429 Too Many Requests. |
  | `bad_request` | Azure rejected the language or the audio. |
  | `service_error` | Azure returned a server error. |
  | `network` / `timeout` | Azure couldn't be reached or didn't answer in time. |
  | `queue_full` / `queue_timeout` / `buffer_full` | F0 queue limits were hit (see [Speech to text](#speech-to-text)). |
  | `bad_audio` | The audio wasn't 16 kHz, 16-bit, mono PCM. |

- If the voice list in the assistant settings is empty, the list couldn't be loaded from Azure at startup (a warning is logged). You can still type a voice name in the integration options; the list is loaded again when the integration reloads.
- The Azure key is only sent in request headers. It is never written to the log.

## Uninstalling

1. In **Settings → Voice assistants**, switch any assistant that uses Azure Speech to another speech-to-text and text-to-speech engine.
2. Delete any Utility Meter helpers you created for the usage sensors.
3. Go to **Settings → Devices & services → Azure Speech → ⋮ → Delete**.
4. Delete `<config>/custom_components/azure_speech` and restart Home Assistant.

## Development

The core logic doesn't depend on Home Assistant and is tested against local fake Azure servers. Neither Home Assistant nor an Azure account is needed to run the tests, only Python 3.14:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install pytest pytest-asyncio aiohttp
.venv/Scripts/python -m pytest
```

`tools/make_icon.py` (needs Pillow) regenerates `brand/icon.png` (256 px) and `brand/icon@2x.png` (512 px).

The `backup/` folder holds copies of an assist pipeline configuration from before it was switched to this integration. They aren't needed for installation.
