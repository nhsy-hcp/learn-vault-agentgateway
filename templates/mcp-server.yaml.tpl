apiVersion: v1
kind: Namespace
metadata:
  name: orders-mcp
---
apiVersion: v1
kind: ServiceAccount
metadata:
  name: mcp-server
  namespace: orders-mcp
automountServiceAccountToken: false
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: mcp-server
  namespace: orders-mcp
  labels:
    app.kubernetes.io/name: mcp-server
spec:
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: mcp-server
  template:
    metadata:
      labels:
        app.kubernetes.io/name: mcp-server
    spec:
      serviceAccountName: mcp-server
      automountServiceAccountToken: false # only the Vault-audience token below
      securityContext:
        runAsUser: 10001
        runAsGroup: 10001
        runAsNonRoot: true
        fsGroup: 10001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: mcp-server
          image: ${APP_IMAGE}
          imagePullPolicy: Never # imported with k3d image import
          ports:
            - {name: http, containerPort: 8000}
          # Verifies the Vault identity JWT that agentgateway passes through (no static upstream key)
          env:
            - {name: JWT_ISSUER, value: "http://vault.vault.svc.cluster.local:8200/v1/identity/oidc"}
            - {name: JWT_AUDIENCE, value: mcp-gateway}
            - {name: JWKS_URL, value: "http://vault.vault.svc.cluster.local:8200/v1/identity/oidc/.well-known/keys"}
            # Own PostgreSQL user: Vault dynamic credentials, fetched with the projected SA token
            - {name: VAULT_ADDR, value: "http://vault.vault.svc.cluster.local:8200"}
            - {name: VAULT_AUTH_ROLE, value: mcp-server}
            - {name: SA_TOKEN_FILE, value: /var/run/secrets/vault/token}
            - {name: DB_CREDS_PATH, value: database/creds/mcp-orders}
            - {name: DB_HOST, value: postgres.postgres.svc.cluster.local}
            - {name: DB_NAME, value: orders}
          # TCP probe: every HTTP path requires a JWT
          readinessProbe:
            tcpSocket: {port: http}
            periodSeconds: 5
          livenessProbe:
            tcpSocket: {port: http}
            periodSeconds: 20
          resources:
            requests: {cpu: 20m, memory: 64Mi}
            limits: {memory: 256Mi}
          securityContext:
            readOnlyRootFilesystem: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - {name: tmp, mountPath: /tmp}
            - {name: vault-token, mountPath: /var/run/secrets/vault, readOnly: true}
      volumes:
        - name: tmp
          emptyDir: {medium: Memory}
        - name: vault-token
          projected:
            sources:
              - serviceAccountToken:
                  path: token
                  audience: vault
                  expirationSeconds: 600
---
apiVersion: v1
kind: Service
metadata:
  name: mcp-server
  namespace: orders-mcp
  labels:
    app.kubernetes.io/name: mcp-server
spec:
  selector:
    app.kubernetes.io/name: mcp-server
  ports:
    - {name: http, port: 8000, targetPort: http, appProtocol: http}
