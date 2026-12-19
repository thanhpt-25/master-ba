# Sandbox image of the fastapi-react stack (spec 44 section 6). Built by MasterBA from this folder:
#   masterba sandbox build fastapi-react
# Every allowed dependency is installed here, so tests run with no network. The base is the
# Playwright image (Node.js and the browsers of the ST step, from mcr.microsoft.com); Python 3.12
# comes from Ubuntu 24.04.
FROM mcr.microsoft.com/playwright:v1.66.0-noble
ENV CI=true NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends python3.12 python3.12-venv \
    && rm -rf /var/lib/apt/lists/*
# libfaketime: IT and ST may run the system under test with its clock moved into the project's
# working hours (spec 45 section 6); the library sits at one path whatever the architecture.
RUN apt-get update && apt-get install -y --no-install-recommends libfaketime \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /usr/local/lib/faketime \
    && ln -s "$(dpkg -L libfaketime | grep '/libfaketime.so.1$' | head -n 1)" \
       /usr/local/lib/faketime/libfaketime.so.1 \
    && test -e /usr/local/lib/faketime/libfaketime.so.1
WORKDIR /opt/deps
COPY scaffold/backend/requirements.txt scaffold/backend/requirements-dev.txt scaffold/backend/constraints.txt backend/
COPY scaffold/frontend/package.json scaffold/frontend/package-lock.json frontend/
COPY scaffold/e2e/package.json scaffold/e2e/package-lock.json e2e/
# ca/*.pem: extra CA certificates for a proxy that re-signs TLS (MASTERBA_SANDBOX_CA_FILE);
# used during the build only (a CA certificate is public data, not a secret).
COPY ca/ /tmp/ca/
RUN if ls /tmp/ca/*.pem >/dev/null 2>&1; then cat /tmp/ca/*.pem > /tmp/extra-ca.pem; \
      export NODE_EXTRA_CA_CERTS=/tmp/extra-ca.pem PIP_CERT=/tmp/extra-ca.pem; fi \
    && python3.12 -m venv /opt/venv \
    && pip install --no-cache-dir -r backend/requirements-dev.txt -c backend/constraints.txt \
    && (cd frontend && npm ci) && (cd e2e && npm ci) \
    && npm cache clean --force && rm -rf /tmp/ca /tmp/extra-ca.pem
COPY masterba-step.sh /usr/local/bin/masterba-step
COPY masterba-wait.js /usr/local/bin/masterba-wait
# Vite bundles its config into node_modules/.vite-temp; node_modules is read-only at run time.
RUN chmod 755 /usr/local/bin/masterba-step /usr/local/bin/masterba-wait \
    && mkdir /workspace && chown 1000:1000 /workspace \
    && ln -s /tmp/vite-temp /opt/deps/frontend/node_modules/.vite-temp
USER 1000
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/masterba-step"]
