# Sandbox image of the nestjs-react stack (spec 44 section 6). Built by MasterBA from this folder:
#   masterba sandbox build nestjs-react
# Every allowed dependency is installed here, so tests run with no network. The base is the
# Playwright image (Node.js and the browsers of the ST step, from mcr.microsoft.com).
FROM mcr.microsoft.com/playwright:v1.66.0-noble
ENV CI=true NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false
WORKDIR /opt/deps
COPY scaffold/backend/package.json scaffold/backend/package-lock.json backend/
COPY scaffold/frontend/package.json scaffold/frontend/package-lock.json frontend/
COPY scaffold/e2e/package.json scaffold/e2e/package-lock.json e2e/
# ca/*.pem: extra CA certificates for a proxy that re-signs TLS (MASTERBA_SANDBOX_CA_FILE);
# used during the build only (a CA certificate is public data, not a secret).
COPY ca/ /tmp/ca/
RUN if ls /tmp/ca/*.pem >/dev/null 2>&1; then cat /tmp/ca/*.pem > /tmp/extra-ca.pem; \
      export NODE_EXTRA_CA_CERTS=/tmp/extra-ca.pem; fi \
    && (cd backend && npm ci) && (cd frontend && npm ci) && (cd e2e && npm ci) \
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
