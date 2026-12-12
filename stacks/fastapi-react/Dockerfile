# Sandbox image of the fastapi-react stack (spec 44 section 6). Built by MasterBA from this folder:
#   masterba sandbox build fastapi-react
# Every allowed dependency is installed here, so tests run with no network.
FROM node:24-bookworm-slim AS node

FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && useradd -u 1000 -m app
ENV CI=true NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
WORKDIR /opt/deps
COPY scaffold/backend/requirements.txt scaffold/backend/requirements-dev.txt scaffold/backend/constraints.txt backend/
COPY scaffold/frontend/package.json scaffold/frontend/package-lock.json frontend/
# ca/*.pem: extra CA certificates for a proxy that re-signs TLS (MASTERBA_SANDBOX_CA_FILE);
# used during the build only (a CA certificate is public data, not a secret).
COPY ca/ /tmp/ca/
RUN if ls /tmp/ca/*.pem >/dev/null 2>&1; then cat /tmp/ca/*.pem > /tmp/extra-ca.pem; \
      export NODE_EXTRA_CA_CERTS=/tmp/extra-ca.pem PIP_CERT=/tmp/extra-ca.pem; fi \
    && python -m venv /opt/venv \
    && pip install --no-cache-dir -r backend/requirements-dev.txt -c backend/constraints.txt \
    && (cd frontend && npm ci) && npm cache clean --force && rm -rf /tmp/ca /tmp/extra-ca.pem
COPY masterba-step.sh /usr/local/bin/masterba-step
# Vite bundles its config into node_modules/.vite-temp; node_modules is read-only at run time.
RUN chmod 755 /usr/local/bin/masterba-step && mkdir /workspace && chown app:app /workspace \
    && ln -s /tmp/vite-temp /opt/deps/frontend/node_modules/.vite-temp
USER app
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/masterba-step"]
