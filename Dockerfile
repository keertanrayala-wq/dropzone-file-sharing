FROM python:3.12-slim
WORKDIR /app
COPY server.py index.html style.css app.js ./
ENV PORT=10000
ENV DROPZONE_DATA=/var/data/dropzone
EXPOSE 10000
CMD ["python", "server.py"]
