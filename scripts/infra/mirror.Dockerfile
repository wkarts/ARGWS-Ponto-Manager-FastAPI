ARG UPSTREAM_IMAGE
FROM ${UPSTREAM_IMAGE}
ARG PONTO_IMAGE_SOURCE
ARG PONTO_UPSTREAM
LABEL org.opencontainers.image.source=${PONTO_IMAGE_SOURCE} \
      org.opencontainers.image.base.name=${PONTO_UPSTREAM}
