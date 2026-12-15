# azure_stt – Azure Speech STT za Home Assistant (u hodu)

Custom komponenta: STT entitet `stt.azure_stt` šalje zvuk Azureu dok stiže
(REST servis za kratke snimke, chunked prijenos: WAV zaglavlje pa PCM dijelovi),
senzor `sensor.azure_stt_status` pokazuje idle / listening / queued / processing.

- Kod: `custom_components/azure_stt/` (na HA: `/config/custom_components/azure_stt/`)
- Testovi: `.venv/Scripts/python -m pytest` (65 testova, bez HA i bez Azurea)
- Ikona: `tools/make_icon.py` → `brand/icon.png` (256) i `brand/icon@2x.png` (512)

## Potrošnja
Azure naplaćuje „hours of audio sent to the service, billed in second increments“;
F0 ima 5 audio sati besplatno mjesečno.
- `sensor.azure_stt_audio_sent_to_azure`: ukupno poslanih sekundi (total_increasing),
  svaki pokušaj zaokružen na cijelu sekundu prema gore; `exact_seconds` bez zaokruživanja.
- Helper Utility Meter `sensor.azure_stt_mjesecna_potrosnja`: mjesečni ciklus, reset 1. u mjesecu.
- Ne broji: provjeru ključa iz forme (~1 s) ni druge aplikacije na istom Speech resursu.

## Ograničenja (const.py)
- Najviše 60 s zvuka po zahtjevu; dulje se reže na 60 s uz upozorenje u logu.
- F0: jedan zahtjev odjednom; ostali čekaju najviše 20 s, najviše 2 u redu,
  međuspremnik najviše 30 s zvuka. Greške: `queue_timeout`, `queue_full`, `buffer_full`.
- Jedan ponovni pokušaj za 429 (bez kvote), mrežnu grešku, 5xx i status `Error`.
- 401/403 → reauth; 403/429 s tekstom o kvoti → `quota` (bez reautha).

## Povratak na staro
1. Asistent natrag na Google: Postavke → Glasovni asistenti → „Asistent” →
   Pretvaranje govora u tekst: **Google Cloud** (`stt.google_cloud`), jezik hr-HR.
   Prijašnje postavke: `backup/pipeline-Asistent-before.json`;
   kopija datoteke: `backup/assist_pipeline.pipelines.2026-12-15-before-azure-stt`
   (vraćati je samo dok HA ne radi, ne dok radi).
2. Brisanje integracije: Postavke → Uređaji i usluge → Azure STT → ⋮ → Obriši.
3. Brisanje helpera: Postavke → Uređaji i usluge → Pomoćnici → „Azure STT mjesečna potrošnja“ → Obriši.
4. Brisanje mape `\\192.168.3.10\config\custom_components\azure_stt`, zatim restart HA.
