FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8000
# Demo mode: submit alerts with {"scenario": "s01_oom"} to use simulated environments.
# Web UI + API on $PORT (Render, Railway and Hugging Face Spaces set it). Set LLM_* as secrets, never in the image.
ENV TRUST_PROXY=1
CMD ["python", "-m", "triage.webapp", "--host", "0.0.0.0"]
