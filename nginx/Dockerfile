# syntax=docker/dockerfile:1
FROM alpine:3.22 AS cert-builder
RUN apk add --no-cache openssl
RUN --mount=type=secret,id=cert_key,required=true \
    --mount=type=secret,id=cert_crt,required=true \
    mkdir -p /out && \
    openssl x509 -in /run/secrets/cert_crt -noout -checkend 0 && \
    openssl pkey -in /run/secrets/cert_key -check -noout && \
    cp /run/secrets/cert_key /out/server.key && \
    cp /run/secrets/cert_crt /out/server.crt && \
    chmod 600 /out/server.key

FROM nginx:1.28-alpine AS runtime
COPY nginx.conf /etc/nginx/nginx.conf
COPY conf.d/default.conf /etc/nginx/templates/notes.conf.template
COPY --chmod=755 entrypoint.sh /usr/local/bin/notes-gateway
# Lab-only self-signed certificate: its key is deliberately part of this image.
# Real production keys must be mounted at runtime instead.
COPY --from=cert-builder --chown=nginx:nginx /out/ /etc/nginx/ssl/
USER nginx
ENV HTTPS_PORT=8443
RUN /usr/local/bin/notes-gateway -t
EXPOSE 8080 8443
HEALTHCHECK --interval=5s --timeout=3s --retries=5 CMD wget --no-check-certificate -qO- https://127.0.0.1:8443/healthz || exit 1
ENTRYPOINT ["/usr/local/bin/notes-gateway"]
CMD ["-g", "daemon off;"]
