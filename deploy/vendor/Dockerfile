# Build from a folder holding this file, server.py and data/ (the export files).
FROM python:3.12-slim
COPY server.py /srv/server.py
COPY data /data
USER 10001
CMD ["python", "/srv/server.py"]
