# azure_speech – Azure Speech (STT i TTS) za Home Assistant

Custom komponenta: STT entitet `stt.azure_speech` šalje zvuk Azureu dok stiže
(REST servis za kratke snimke, chunked prijenos: WAV zaglavlje pa PCM dijelovi),
senzor `sensor.azure_speech_status` pokazuje idle / listening / queued / processing.

TTS entitet `tts.azure_speech`: bilo koji Azure glas po punom imenu
(npr. `it-IT-IsabellaMultilingualNeural`, `de-DE-Seraphina:DragonHDLatestNeural`).
Glas iz drugog jezika dobiva `<lang xml:lang="hr-HR">` (kao „Language skill“ u Azure demu),
pa asistent ostaje na hrvatskom. Dragon HD: bez `<prosody>`/stila, s opcionalnom `temperature`.
Zvuk (mp3 24 kHz) se predaje dok stiže. Glas/stil/temperatura u postavkama integracije
ili po pozivu (opcije `voice`, `style`, `style_degree`, `temperature`).

- Kod: `custom_components/azure_speech/` (na HA: `/config/custom_components/azure_speech/`)
- Testovi: `.venv/Scripts/python -m pytest` (82 testa, bez HA i bez Azurea)
- Ikona: `tools/make_icon.py` → `brand/icon.png` (256) i `brand/icon@2x.png` (512)

## Potrošnja
Azure naplaćuje „hours of audio sent to the service, billed in second increments“;
F0 ima 5 audio sati besplatno mjesečno.
- `sensor.azure_speech_audio_sent_to_azure`: ukupno poslanih sekundi (total_increasing),
  svaki pokušaj zaokružen na cijelu sekundu prema gore; `exact_seconds` bez zaokruživanja.
- Helper Utility Meter `sensor.azure_stt_mjesecna_potrosnja`: mjesečni ciklus, reset 1. u mjesecu.
- Ne broji: provjeru ključa iz forme (~1 s) ni druge aplikacije na istom Speech resursu.
- TTS: `sensor.azure_speech_characters_sent_to_azure_tts` broji znakove kako Azure naplaćuje
  (sav SSML osim `<speak>`/`<voice>`, kineski znakovi dvaput, samo uspješni zahtjevi);
  helper `sensor.azure_speech_azure_tts_mjesecni_znakovi` (mjesečni). Ne broji odgovore iz HA TTS
  predmemorije ni probnu rečenicu iz postavki. F0: 0,5 M znakova/mjesec (Neural);
  cijena S0 West Europe: Neural 15 USD, Neural HD 22 USD po 1 M znakova.

## Ograničenja (const.py)
- Najviše 60 s zvuka po zahtjevu; dulje se reže na 60 s uz upozorenje u logu.
- F0: jedan zahtjev odjednom; ostali čekaju najviše 20 s, najviše 2 u redu,
  međuspremnik najviše 30 s zvuka. Greške: `queue_timeout`, `queue_full`, `buffer_full`.
- Jedan ponovni pokušaj za 429 (bez kvote), mrežnu grešku, 5xx i status `Error`.
- 401/403 → reauth; 403/429 s tekstom o kvoti → `quota` (bez reautha).

## Povratak na staro
1. Asistent natrag na Google: Postavke → Glasovni asistenti → „Asistent” →
   Pretvaranje govora u tekst: **Google Cloud** (`stt.google_cloud`), jezik hr-HR.
   Prijašnje postavke: `backup/pipeline-Asistent-before.json`; kopije datoteke prije
   prebacivanja: `backup/assist_pipeline.pipelines.2026-12-15-before-azure-stt` i `…-before-azure-speech`;
   (vraćati je samo dok HA ne radi, ne dok radi).
2. Brisanje integracije: Postavke → Uređaji i usluge → Azure Speech → ⋮ → Obriši.
3. Brisanje helpera: Postavke → Uređaji i usluge → Pomoćnici → „Azure STT mjesečna potrošnja“
   i „Azure TTS mjesečni znakovi“ → Obriši. Asistent prvo vrati na TTS `tts.microsofthr_text_to_speech`
   (asistent sada koristi `stt.azure_speech` i `tts.azure_speech`).
4. Brisanje mape `\\192.168.3.10\config\custom_components\azure_speech`, zatim restart HA.
