# Sandbox image of the nestjs-react stack (spec 44 section 6). Built by MasterBA from this folder:
#   masterba sandbox build nestjs-react
# Every allowed dependency is installed here, so tests run with no network.
FROM node:24-bookworm-slim
ENV CI=true NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false
WORKDIR /opt/deps
COPY scaffold/backend/package.json scaffold/backend/package-lock.json backend/
COPY scaffold/frontend/package.json scaffold/frontend/package-lock.json frontend/
# ca/*.pem: extra CA certificates for a proxy that re-signs TLS (MASTERBA_SANDBOX_CA_FILE);
# used during the build only (a CA certificate is public data, not a secret).
COPY ca/ /tmp/ca/
RUN if ls /tmp/ca/*.pem >/dev/null 2>&1; then cat /tmp/ca/*.pem > /tmp/extra-ca.pem; \
      export NODE_EXTRA_CA_CERTS=/tmp/extra-ca.pem; fi \
    && (cd backend && npm ci) && (cd frontend && npm ci) \
    && npm cache clean --force && rm -rf /tmp/ca /tmp/extra-ca.pem
COPY masterba-step.sh /usr/local/bin/masterba-step
# Vite bundles its config into node_modules/.vite-temp; node_modules is read-only at run time.
RUN chmod 755 /usr/local/bin/masterba-step && mkdir /workspace && chown node:node /workspace \
    && ln -s /tmp/vite-temp /opt/deps/frontend/node_modules/.vite-temp
USER node
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/masterba-step"]
