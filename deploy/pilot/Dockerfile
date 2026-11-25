FROM python:3.12.16-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.txt
COPY src /app/src
COPY deploy/pilot/storage-contract-probe.py /opt/pulseiq/deploy/pilot/storage-contract-probe.py
RUN groupadd --gid 10001 pulseiq && useradd --uid 10001 --gid 10001 --no-create-home pulseiq
USER 10001:10001
ENTRYPOINT ["python", "-m", "pulseiq.pilot_runtime"]
