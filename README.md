# Azure Speech for Home Assistant

[![Buy me a coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/dankocrnkovic)

A custom integration that connects Home Assistant's voice assistant to [Azure AI Speech](https://learn.microsoft.com/azure/ai-services/speech-service/). It provides:

- **Speech to text** (`stt.azure_speech`). Audio is streamed to Azure as it arrives from the voice satellite, so recognition starts before the speaker has finished.
- **Text to speech** (`tts.azure_speech`). Any Azure voice can be used, including multilingual and Dragon HD voices, and it can be made to speak the assistant's language.
- **Replies on a room speaker.** A voice satellite, such as a wall panel, can listen while a speaker in the same room (for example a Google Nest Mini) plays its replies.
- **Sensors** that show what the integration is doing and how much billable usage it has sent to Azure.

## Quick install

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dankocrnkovic&repository=AzureSpeech&category=integration)

1. Select the button above to open this repository in HACS on your Home Assistant, or add `https://github.com/dankocrnkovic/AzureSpeech` as a custom repository of type **Integration** in HACS.
2. Select **Download**, then restart Home Assistant.
3. Add the integration:

   [![Open your Home Assistant instance and start setting up Azure Speech.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=azure_speech)

You need an Azure Speech key and region (see [Requirements](#requirements)). [Installation](#installation) has the details and the manual way.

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

### Replies on a room speaker

- **Listen on one device, answer on another.** For each satellite that has a *room*, the reply of every conversation is played on the room's speaker. It works with any conversation agent, local commands, custom sentences and the short confirmation sound, and with any text-to-speech engine in the assistant.
- **No extra synthesis.** The speaker plays the same text-to-speech stream that the satellite gets, so the reply is synthesized once. A repeated answer comes from Home Assistant's TTS cache for both.
- **Muted panel.** Optionally, the satellite's own media player is muted for the conversation and unmuted when it ends. The satellite still plays the reply silently, so it knows when the reply is over, and with a follow-up question it listens again at the right moment.
- **Head start for Cast speakers.** When the satellite starts listening, an idle Cast speaker (such as a Nest Mini) is told to start its media receiver, so it is ready by the time the reply exists. A speaker that is playing, paused or buffering is left alone.
- **Fallback.** A satellite without a room, or whose speaker is unavailable, answers itself as before. If the speaker refuses the reply, the satellite is unmuted so the reply is heard from it.
- **Limits.** Only conversation replies go to the speaker. Announcements (`assist_satellite.announce`) and timer alarms still play on the satellite, and so does the short sound with which Home Assistant 2027.1 and later asks for the command when nobody speaks after the wake word. If the room's speaker is playing music, the reply interrupts it, and it does not resume. A Cast speaker that was not ready (for example because it was playing music) starts about 1–2 seconds later than the satellite would.

### Sensors

| Entity | What it shows |
| --- | --- |
| `sensor.azure_speech_status` | `idle`, `listening`, `queued` or `processing`. Attributes include active and queued requests, total and failed requests, and details of the last request: status, error, latency, queue wait, audio length, confidence, and whether it was cut at 60 s. Recognized text is never stored. It also shows how many replies were played on room speakers, and the speaker and error of the last one. |
| `sensor.azure_speech_audio_sent_to_azure` | Total seconds of audio sent to Azure for speech to text (`total_increasing`). Each attempt, including retries, is rounded up to a whole second, the way Azure bills. The `exact_seconds` attribute has the unrounded total. |
| `sensor.azure_speech_characters_sent_to_azure_tts` | Total characters sent to Azure text to speech, counted the way Azure bills them (see [Usage and billing](#usage-and-billing)). |

The two usage sensors keep their totals across restarts.

## Requirements

- A recent Home Assistant release. The integration uses Python 3.14 syntax, so it needs a Home Assistant version that runs on Python 3.14.
- An Azure **Speech** resource on the Free F0 or Standard S0 tier. You need its key and its region:
  1. In the [Azure portal](https://portal.azure.com), create a *Speech service* resource.
  2. Open the resource and go to **Keys and Endpoint**. Copy **Key 1** (or Key 2) and the **Location/Region** in short form, for example `westeurope`.

## Installation

### With HACS

The integration isn't in the HACS default list yet, so add this repository as a custom repository:

1. Use the **Open in HACS** button in [Quick install](#quick-install), or in HACS open **⋮ → Custom repositories**, enter `https://github.com/dankocrnkovic/AzureSpeech`, choose the type **Integration** and select **Add**.
2. Find **Azure Speech** in HACS, select **Download**, and pick the latest release.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and search for **Azure Speech**.

HACS offers only published releases, not the default branch, and shows new releases as updates.

### Manually

1. Download `azure_speech.zip` from the latest [release](https://github.com/dankocrnkovic/AzureSpeech/releases) and unpack it into `<config>/custom_components/azure_speech/`, so that you have `<config>/custom_components/azure_speech/manifest.json`. You can do this with the Samba share, the File editor / Studio Code Server add-ons, or SSH.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Azure Speech**.

Home Assistant 2026.3 or later is needed. From that version Home Assistant shows the icon shipped in the integration's `brand/` folder.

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

### Rooms: replies on another speaker

A room links a satellite that listens to a speaker that plays its replies. Open **Settings → Devices & services → Azure Speech** and select **Add room**. Each room is listed under the integration and can be changed or deleted there.

| Field | Description |
| --- | --- |
| **Satellite (panel)** | The voice satellite that listens, for example `assist_satellite.bedroom_panel`. Each satellite can have one room. |
| **Speaker for replies** | The media player that plays the replies, for example `media_player.bedroom_speaker`. |
| **Mute the panel while it answers** | On by default. Mutes the media player on the satellite's device from the moment the satellite starts processing a command until it is idle again. A panel that was already muted is left alone. |

Rooms apply at once; nothing needs to change in the voice assistant. A satellite without a room keeps answering itself.

The speaker loads the reply from Home Assistant, so it has to reach Home Assistant's internal URL (**Settings → System → Network**). If `tts.speak` already works on that speaker, it does.

How it works: when the satellite starts responding, the integration takes the text-to-speech stream of its current conversation (Home Assistant announces it when the conversation starts) and plays it on the speaker with `media_player.play_media`. It reads the stream from the records Home Assistant keeps for the voice assistant's debug view. If a future Home Assistant version changes these, a warning is logged and the satellites answer themselves.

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

Azure bills speech to text by "hours of audio sent to the service, billed in second increments", and text to speech by characters.

### Free (F0) and paid (S0) compared

| | Free (F0) | Paid (S0), pay as you go |
|---|---|---|
| Speech to text (real-time, standard) | 5 audio hours per month | $1.00 per audio hour |
| Neural text to speech | 0.5 million characters per month | $15 per 1M characters |
| Neural HD text to speech (`:DragonHD…` voices) | not listed for F0 | $22 per 1M characters |
| Concurrent speech-to-text requests | 1, not adjustable (this integration queues the rest) | 100 by default, adjustable |
| Text-to-speech requests | 20 per 60 seconds, not adjustable | 30 per second by default, adjustable up to 1,000 |
| When the allowance runs out | Azure rejects requests, reported here as `quota`, until the monthly allowance renews | billed per use |

The F0 amounts and quotas are taken from Microsoft's [pricing page](https://azure.microsoft.com/pricing/details/cognitive-services/speech-services/) and [quotas and limits](https://learn.microsoft.com/azure/ai-services/speech-service/speech-services-quotas-and-limits). The S0 prices are list prices in USD for West Europe from the [Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices), checked in December 2026. Prices differ by region and change over time, so check the pricing page before relying on them.

- **Which voices are HD.** Azure's voice list gives each voice a type. `NeuralHD` voices include `:DragonHD` and `:DragonHDOmni` voices, and the `MAI-Voice` voices without "Flash" in the name. `Neural` voices include the ordinary ones (`hr-HR-GabrijelaNeural`, `…MultilingualNeural`), plain `:Dragon` voices such as `en-US-Ava:DragonLatestNeural`, and the "Flash" variants (`:DragonHDFlash`, `MAI-Voice-…-Flash`). The pricing page lists only Neural voices under F0, so an HD voice may not be covered by the free allowance. Use a `Neural` voice if you want to stay safely within the free tier.
- **Text-to-speech rate on F0.** This integration does not throttle text to speech. More than 20 requests a minute, for example many different announcements on many speakers at once, can be rejected; a rejected request is retried once.
- **Upgrading.** You can change the tier in the Azure portal (Speech resource → **Pricing tier**). The new quotas may take a few hours to apply. Then set **Resource tier** to **S0** in this integration's options, so requests are no longer queued.

### Compared with Google Cloud

This integration works only with Azure. For comparison, Home Assistant's built-in [Google Cloud](https://www.home-assistant.io/integrations/google_cloud/) integration offers speech to text and text to speech through Google Cloud. Google has no separate free tier: each billing account gets a monthly free amount, and anything above it is billed.

| | Free per month | Price above the free amount |
|---|---|---|
| Speech to text, V1 standard models | 60 minutes | $0.016 per minute ($0.96 per hour) with data logging, $0.024 per minute ($1.44 per hour) without |
| Speech to text, V2 standard | none | $0.016 per minute ($0.96 per hour) |
| Text to speech, Standard and WaveNet voices | 4 million characters | $4 per 1M characters |
| Text to speech, Neural2 and Polyglot voices | 1 million characters | $16 per 1M characters |
| Text to speech, Chirp 3: HD voices | 1 million characters | $30 per 1M characters |
| Text to speech, Studio voices | 1 million characters | $160 per 1M characters |

Both providers bill speech to text by the second and count SSML markup as billable text to speech characters.

The differences that matter for a voice assistant:

- **Free speech to text.** Azure F0 includes 5 hours a month and Google 1 hour (V1 only). With Google, billing starts after about 700–1,200 commands a month. Above the free amount the price is about the same, roughly $1 per hour.
- **Free text to speech.** Google includes more: 1–4 million characters, depending on the voice type, against Azure F0's 0.5 million.
- **Croatian.** For `hr-HR`, Google offers only Chirp 3: HD voices (30 of them), its most expensive voice type after Studio. Azure has Croatian Neural voices (`hr-HR-GabrijelaNeural`, `hr-HR-SreckoNeural`) and a Dragon voice, all at the Neural price. For speech to text, Google supports `hr-HR` only with the Chirp models (`chirp`, `chirp_2`, `chirp_3`) of the V2 API, and only in some regions. The 60 free V1 minutes therefore don't apply to Croatian, and every minute is billed.
- **Limits.** Google has no one-request-at-a-time limit like Azure F0: speech to text allows 900 requests per minute, and text to speech 200–1,000 requests per minute depending on the voice type. A synchronous recognition request can be about one minute long, similar to Azure's 60-second limit for short audio.

The Google figures come from the [Speech-to-Text pricing](https://cloud.google.com/speech-to-text/pricing), [Text-to-Speech pricing](https://cloud.google.com/text-to-speech/pricing), quota pages, [voice list](https://cloud.google.com/text-to-speech/docs/list-voices-and-types) and [Speech-to-Text languages](https://cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages), checked in December 2026. Prices are list prices in USD.

### Compared with OpenAI

Home Assistant's [OpenAI](https://www.home-assistant.io/integrations/openai_conversation/) integration also offers speech to text and text to speech. OpenAI has no free amount for its audio APIs: every request is billed.

| | Price |
|---|---|
| Speech to text, `gpt-transcribe` | about $0.0045 per minute ($0.27 per hour) |
| Speech to text, `gpt-4o-mini-transcribe` | about $0.003 per minute ($0.18 per hour) |
| Speech to text, `gpt-4o-transcribe` and Whisper | about $0.006 per minute ($0.36 per hour) |
| Text to speech, `tts-1` | $15 per 1M characters |
| Text to speech, `tts-1-hd` | $30 per 1M characters |
| Text to speech, `gpt-4o-mini-tts` | $0.60 per 1M text tokens plus $12 per 1M audio tokens |
| Text to speech, `gpt-realtime-2.1-mini` (Realtime API) | $20 per 1M audio output tokens, about $0.024 per minute of speech |

The differences that matter for a voice assistant:

- **Shutdown dates.** OpenAI has deprecated `tts-1`, `tts-1-hd` and `gpt-4o-mini-tts`; they shut down on 6 January 2027. Its suggested replacement, `gpt-realtime-2.1-mini`, works only through the Realtime API, not the speech endpoint. `whisper-1`, `gpt-4o-transcribe` and `gpt-4o-mini-transcribe` shut down on 26 February 2027, leaving `gpt-transcribe`.
- **Speech to text is cheaper.** `gpt-transcribe` costs about a quarter of Azure's S0 price: 1,000 commands of 4 seconds cost about $0.30, against about $1.10 on Azure S0. But there are no free minutes, whereas Azure F0 includes 5 hours. OpenAI transcribes a finished recording, so it can only start once the speaker has stopped. Azure receives the audio while the speaker is talking. Live transcription through the Realtime API costs $0.017 per minute.
- **Text to speech costs about the same.** `tts-1` has the same price per character as Azure Neural, though it is billed for plain text with no SSML. With the realtime model, a reply of about 100 characters (6–7 seconds of speech) costs about $0.0026, so 1,000 replies cost about $2.60, against about $2.30 on Azure S0.
- **Croatian.** OpenAI's 13 built-in voices (`alloy`, `ash`, `coral`, `marin`, `cedar` and others) are, in OpenAI's words, "optimized for English". It says text to speech follows Whisper's language support, which includes Croatian, but there are no Croatian voices. Whisper recognizes Croatian; the speech-to-text guide doesn't list the languages of `gpt-transcribe`.

The OpenAI figures come from the [pricing page](https://developers.openai.com/api/docs/pricing), the [text-to-speech](https://developers.openai.com/api/docs/guides/text-to-speech) and [speech-to-text](https://developers.openai.com/api/docs/guides/speech-to-text) guides, and the [Realtime cost guide](https://developers.openai.com/api/docs/guides/voice-latency-cost), which gives 1 audio output token per 50 ms. They were checked in December 2026. Per-minute speech-to-text prices are OpenAI's estimates; some models are billed by tokens.

### Estimating usage

Rough figures for a household, as a guide:

- **A voice command** is typically 3–5 seconds of audio. The 5 free hours (18,000 seconds) cover 3,600–6,000 commands a month, roughly 120–200 a day. On S0, 1,000 commands of 4 seconds cost about $1.10.
- **A spoken reply** is the text plus the SSML markup that is billed with it. A 100-character reply with a `<prosody>` element is about 150–160 billable characters, so 0.5 million characters cover about 3,000 replies a month, roughly 100 a day. On S0, 1,000 such replies cost about $2.30. With an HD voice they cost about $2.20, because HD voices get no `<prosody>` element and so each reply is only about 100 characters, but at the higher HD price.
- **Announcements from automations** with `cache: true` are billed only the first time Home Assistant synthesizes each distinct message. After that they're played from the cache. Changing the text, voice, language or any option creates a new cache entry, which is billed once.

So a typical home stays within F0. On S0 it would cost a few dollars a month.

### Usage sensors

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

- For [rooms](#rooms-replies-on-another-speaker), `last_reply_error` shows why the last reply could not be played on the room's speaker:

  | Code | Meaning |
  | --- | --- |
  | `speaker_failed` | The speaker refused or failed to play the reply (details in the log). The satellite was unmuted. |
  | `stream_not_found` | The text-to-speech stream of the conversation was already gone. |

  A satellite that answers itself although it has a room usually means its speaker was unavailable at that moment, or the conversation produced no spoken reply.

- If the voice list in the assistant settings is empty, the list couldn't be loaded from Azure at startup (a warning is logged). You can still type a voice name in the integration options; the list is loaded again when the integration reloads.
- The Azure key is only sent in request headers. It is never written to the log.

## Uninstalling

1. In **Settings → Voice assistants**, switch any assistant that uses Azure Speech to another speech-to-text and text-to-speech engine.
2. Delete any Utility Meter helpers you created for the usage sensors.
3. Go to **Settings → Devices & services → Azure Speech → ⋮ → Delete**.
4. Remove Azure Speech in HACS, or delete `<config>/custom_components/azure_speech` if you installed it manually, and restart Home Assistant.

## Development

The core logic doesn't depend on Home Assistant and is tested against local fake Azure servers. Neither Home Assistant nor an Azure account is needed to run the tests, only Python 3.14:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements_test.txt
.venv/Scripts/python -m pytest
.venv/Scripts/ruff check .
```

`tools/make_icon.py` (needs Pillow) regenerates `brand/icon.png` (256 px) and `brand/icon@2x.png` (512 px).

### Checks and releases

The **Validate** workflow runs on every push to `main`, on pull requests and once a week. It runs the tests and Ruff on Python 3.14, Home Assistant's `hassfest`, and the HACS checks.

To publish a release:

1. Set `version` in `custom_components/azure_speech/manifest.json`, for example `0.5.0`, and commit it.
2. Tag the commit with the same version and push the tag:

   ```powershell
   git tag v0.5.0
   git push origin v0.5.0
   ```

The **Release** workflow then runs the tests, Ruff and hassfest. It skips the HACS checks, which look at the GitHub repository rather than the code. It stops if the tag and the manifest version differ. Otherwise it builds `azure_speech.zip` from the integration folder and publishes a GitHub release with notes generated from the commits.

## License

[MIT](LICENSE)
