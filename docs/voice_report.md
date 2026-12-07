# Voice implementation and verification

## English transcription quality upgrade (2026-12-07)

The user reported poor English transcription with `tiny.en`. Installed the official `Systran/faster-whisper-small.en` weights (483,545,366 bytes; SHA256 checked against the official repository metadata) and selected `STT_MODEL=small.en` in the ignored local configuration and documented defaults. The decoder now uses beam size 5, temperature 0, and VAD with threshold 0.35, 200 ms minimum speech, 400 ms minimum silence and 300 ms padding. Recording requests mono capture, echo cancellation, noise suppression and automatic gain control, and encodes at a requested 128 kbps; browser/hardware support determines which capture constraints are honored. Audio remains in memory on the server.

`scripts/compare_stt_quality.py` compared the previous tiny/greedy profile against the new production small/beam profile, CPU int8 with two threads. It used the same 15 existing SAPI English fixtures plus attenuated copies with deterministic additive 8 dB SNR noise. Each variant contains 91 reference words. Model loading is excluded from the per-request timings below; these are in-process timings, not browser latency.

| Profile | Variant (n) | Word errors / words | WER | Transcription p50 / p95 ms |
| --- | --- | ---: | ---: | ---: |
| tiny.en, previous greedy | Clean (15) | 0/91 | 0% | 337.65 / 861.11 |
| tiny.en, previous greedy | Attenuated + noise (15) | 3/91 | 3.30% | 309.80 / 864.74 |
| small.en, quality profile | Clean (15) | 0/91 | 0% | 5081.82 / 9689.96 |
| small.en, quality profile | Attenuated + noise (15) | 0/91 | 0% | 4088.04 / 9867.38 |

This comparison changes both model and decoding settings; it does not isolate each change. The limited synthetic sample supports improved robustness on these noisy copies, not a claim of zero errors for real English speakers or accents. The stronger model is intentionally slower. Detailed rows: `docs/stt_quality_comparison.json`. Model source: https://huggingface.co/Systran/faster-whisper-small.en ; decoding documentation: https://github.com/SYSTRAN/faster-whisper .

Frontend TypeScript/Vite build, five STT endpoint tests and seven mocked voice-browser scenarios passed. After restarting the app, `scripts/smoke_stt_browser.cjs` used Chrome's synthetic microphone to exercise actual MediaRecorder/Opus capture through the live `/api/stt` endpoint: `small.en` returned “What materials were used?” and the UI placed it in the editable question with recording stopped. Physical microphone/room/accent accuracy still needs user verification. Earlier tiny-model selection and measurements below describe the previous configuration.

## Browser network error fix (2026-12-07)

`STT_BACKEND=auto` now prefers the installed local transcriber when MediaRecorder and microphone capture are supported. An exposed SpeechRecognition API does not establish that its remote recognition service is reachable; previously the UI selected it anyway and stopped with a network error. Explicit `browser` mode remains available, and auto mode uses browser recognition when the local transcriber is unavailable.

Local recording shows “Listening locally” with a stop/transcribe hint. Press the square stop button after speaking, or wait for the 15-second limit; the transcript appears after recording stops, then follows the existing confidence and auto-send rules through `/api/chat`.

Verified the frontend TypeScript/Vite build and all seven `scripts/e2e_voice.cjs` scenarios, including auto mode with a failing browser service, local transcription and track cleanup, plus browser-only fallback. A Windows SAPI synthetic WAV sent to the running `/api/stt` returned exactly “What materials were used?” from `tiny.en` (confidence 0.677). This verifies the live transcriber, not a physical microphone; real mic input remains a manual check.

## Local transcription fixtures

Fifteen synthetic English questions were generated with Windows SAPI using Microsoft David Desktop and Microsoft Zira Desktop. `scripts/bench_stt.py` sent each WAV through the actual `/api/stt` endpoint, in process, with VAD and CPU int8 models. The test clears the endpoint's rate-limit queue between fixture requests only; production remains limited to 10 per client per minute. Latencies include decoding and transcription; the first request for each model also loads it.

| Model | Endpoint successes | Word errors / reference words | WER | Latency p50 / p95 |
| --- | ---: | ---: | ---: | ---: |
| tiny.en | 15/15 | 0/91 | 0% | 513.99 / 2974.65 ms |
| base.en | 15/15 | 0/91 | 0% | 3247.36 / 5231.28 ms |

The sample contains clean, synthetic US-English speech from two voices and does not measure performance for real speakers, background noise or accents. Tiny was selected because it matched base on this sample and was faster. An additional Windows Microsoft Ravi English (India) fixture was transcribed correctly, and an Opus/WebM version of the first fixture was transcribed correctly through the live endpoint in 905.54 ms. The 15 synthetic WAVs can be regenerated without storing visitor audio:

```powershell
.\scripts\voice_fixtures.ps1 -OutputDir "$env:TEMP\museum-voice-fixtures"
python scripts/bench_stt.py --fixtures "$env:TEMP\museum-voice-fixtures"
```

The generated synthetic fixtures remain in the chosen fixture folder until removed; the app itself never saves uploaded audio. Raw synthetic results are in `stt_fixture_results.jsonl`. Five field questions and the English India fixture were also sent through live `/api/stt` → `/api/chat` → scores (`voice_answer_samples.jsonl`); five further narrative questions followed the same route, with three generated answers and two refusals (`voice_narrative_samples.jsonl`). These check the pipeline, not factual correctness.

## Speech playback, languages and timing

Mocked Chromium checks passed for desktop and mobile recognition, interim and final transcripts, confidence handling, auto-send, scores-before-playback, low-score suppression, manual play/pause/stop, voice discovery, no-voice hints, permission and network errors, missing microphones, navigation cleanup, insecure contexts and the MediaRecorder server fallback. These are simulated devices. Chromium listed English US and English India voices; Windows also listed Microsoft Ravi and Microsoft Heera for English India. No Hindi or Bengali voices were observed. A single Hindi and Bengali text question each produced a refusal (`voice_language_checks.json`), so those options remain disabled; this is not a comprehensive language evaluation.

Four matched narrative questions before loading Whisper and four after loading it gave local-model TTFT medians of **3166.03 ms before** and **3245.15 ms after**. The first local transcription, including lazy model load, took 1973.54 ms. This small sequential sample cannot establish whether loading Whisper has no effect on TTFT; CPU and model-cache variation remain possible. Raw timing rows are in `voice_ttft_results.jsonl`.

## Real-voice check (Part 5.8)

**SKIPPED**: `data/voice_real/` does not exist in this workspace, so no human voice recordings were tested. The current default remains `STT_MODEL=tiny.en` based on synthetic SAPI fixtures (0% WER, p50 513.99 ms vs 3247.36 ms for `base.en`). To run the real-voice check later:

1. Create `data/voice_real/` and place 16 kHz mono `.wav` (or `.webm`) recordings inside it (for example `q01.wav`, `q02.wav`, ...).
2. Add `data/voice_real/questions.txt` mapping each filename to its exact spoken reference text (e.g. `q01.wav|What materials were used?`, one per line) or a `manifest.json` matching `scripts/bench_stt.py` (`[{"id": 1, "filename": "q01.wav", "question": "...", "voice": "human"}]`).
3. Run `python scripts/bench_stt.py --fixtures data/voice_real` and compare `tiny.en` vs `base.en` WER and latency; keep `tiny.en` unless `base.en` is clearly more accurate on your recordings.

## Unverified - manual steps

1. From the project directory run `.\scripts\dev.ps1`, open `http://localhost:5173`, and open an artifact. Press the microphone, allow permission, speak a question and check that interim words appear and the final question is sent. If asked to review a low-confidence transcript, edit it and press Send.
2. With speakers or headphones connected, ask a voice question whose faithfulness is at least 72%. After scores appear, check automatic playback, then use the speaker, pause/resume and stop controls. Ask another question while it is speaking and confirm playback stops. For a low-score answer, verify it does not auto-read and that the speaker button still works manually.
3. For a phone, follow the README’s local HTTPS certificate steps, start `.\scripts\dev.ps1 -Https`, connect the phone to the same trusted network, and open `https://<computer-LAN-address>:5173`. Test camera scanning, microphone permission and recording, and speaker playback. These physical-device checks have not been performed.
