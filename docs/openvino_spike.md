# Standalone OpenVINO experiment

The 30-question CPU experiment compared the same Qwen 2.5 1.5B Instruct model family using an OpenVINO INT4_SYM export and Ollama Q4_K_M. They are different quantizations, so output equivalence is not assumed. Both runtimes received the same formatted prompt, and a changing early case marker reduced prefix-cache reuse. These calibration-set examples comprise 17 field and 13 narrative questions; automatic field/anchor containment is a limited quality proxy, not a human assessment.

| Measurement | OpenVINO CPU | Ollama CPU |
| --- | ---: | ---: |
| Median approximate prompt-processing tokens/s | 182.08 | 153.08 |
| Median generation tokens/s | 20.92 | 24.28 |
| Mean deterministic fact-containment score | 0.621 | 0.609 |

OpenVINO's throughput estimate divides input tokens by time to first token, which also includes overhead; Ollama's uses reported prompt-evaluation duration. The two numbers are therefore not identical measurements. The approximate ratio is **1.19×**, below the requested 2× gate; 29 of 30 cases had a usable automatic fact target. The result does not establish equal answer quality. **Decision: do not integrate OpenVINO.** The application still uses Ollama. Full prompts' outputs and timings are in `openvino_spike.jsonl` and the standalone script is `scripts/openvino_spike.py`. Earlier unmatched-prompt and cached-prefix attempts are preserved separately but excluded from the decision.
