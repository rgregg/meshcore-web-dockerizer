# Dockerfile
# syntax=docker/dockerfile:1.7
FROM nginx:alpine
# Static site lives in ./web after unzip
COPY web/* /usr/share/nginx/html/
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD wget -qO- http://127.0.0.1/ >/dev/null 2>&1 || exit 1