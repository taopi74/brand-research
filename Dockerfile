# Container for hosting (e.g. Hugging Face Spaces, Render). Set secrets as environment variables:
# GEMINI_API_KEY, SERPAPI_API_KEY, APP_PASSWORD (required), optional GEMINI_MODEL.
FROM python:3.11-slim
RUN useradd -m -u 1000 user
USER user
ENV PATH="/home/user/.local/bin:$PATH" PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=7860
WORKDIR /home/user/app
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt
COPY --chown=user . .
EXPOSE 7860
CMD ["python", "server.py"]
