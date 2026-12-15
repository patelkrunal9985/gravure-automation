# Gravure pull-worker — no pip dependencies, stdlib only.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY folder_rule.py gravure_worker.py ./

# Runs as root on purpose: the mounted QNAP share is normally owned by admin,
# and the worker only has write access to the single KGAUTOMATION folder it is
# given. If you prefer a non-root user, add:
#     RUN useradd -m -u 1000 worker && chown -R worker /app
#     USER worker
# ...and make sure that uid can write to the host folder you mount.

CMD ["python", "-u", "gravure_worker.py"]
