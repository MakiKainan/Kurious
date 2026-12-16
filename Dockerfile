# Kurious image: the app plus the Vosk model, MiniLM and the Piper voices. Runs via compose.yaml. See docs/installation.md.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# run as uid 1000, not root (the log folder on the server is chowned to it)
RUN useradd -m -u 1000 user

# CPU-only torch first (the default PyPI wheel pulls GBs of CUDA); keep the version in sync with requirements.txt
COPY requirements.txt /tmp/requirements.txt
RUN pip install torch==2.12.1 --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r /tmp/requirements.txt

USER user
ENV HOME=/home/user HF_HOME=/home/user/.cache/huggingface TORCH_THREADS=2 TTS_THREADS=2
# create the app dir as the user so logs/ and cache.db can be written at runtime
RUN mkdir -p $HOME/app
WORKDIR $HOME/app

# models are baked into the image: no downloads at runtime
RUN python -c "import urllib.request as u, zipfile, os; \
u.urlretrieve('https://alphacephei.com/vosk/models/vosk-model-en-us-0.22-lgraph.zip', 'm.zip'); \
zipfile.ZipFile('m.zip').extractall('.'); os.remove('m.zip')" \
 && test -d vosk-model-en-us-0.22-lgraph

COPY --chown=user rerank.py ./
RUN python -c "import rerank; rerank.load_model()"

COPY --chown=user tts.py ./
RUN python tts.py --download

COPY --chown=user . .

EXPOSE 7860
CMD ["python", "asr.py", "--host", "0.0.0.0", "--port", "7860", "--no-browser"]
