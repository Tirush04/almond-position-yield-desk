FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app ./app
COPY core ./core
COPY data ./data
COPY officelink ./officelink
RUN useradd --create-home --uid 10001 appuser
USER appuser
ENV PORT=8000
EXPOSE 8000
# One worker on purpose: demo state is in memory and shared by every request.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --no-proxy-headers"]
