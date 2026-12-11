FROM --platform=linux/amd64 ollama/ollama:0.11.10
ENV OLLAMA_MODELS=/models OLLAMA_KEEP_ALIVE=30m OLLAMA_NUM_PARALLEL=1
COPY docker/ollama_models/ /models/
COPY data/Modelfile /tmp/Modelfile
RUN if [ ! -f /models/manifests/registry.ollama.ai/library/museum-guide/1.5b ]; then \
      (ollama serve >/tmp/ollama-build.log 2>&1 & echo $! >/tmp/ollama-build.pid); \
      sleep 8; ollama pull qwen2.5:1.5b-instruct-q4_K_M; ollama create museum-guide:1.5b -f /tmp/Modelfile; \
      kill "$(cat /tmp/ollama-build.pid)"; \
    fi
