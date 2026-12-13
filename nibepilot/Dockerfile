ARG BUILD_FROM=python:3.12-alpine
FROM ${BUILD_FROM}

RUN apk add --no-cache tzdata

ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY backend /app/backend
COPY frontend /app/frontend
COPY config.yaml /app/config.yaml
COPY run.sh /run.sh
RUN chmod a+x /run.sh

EXPOSE 8099

CMD [ "/run.sh" ]
