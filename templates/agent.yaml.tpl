# One demo agent pod. It holds only its projected ServiceAccount token (aud=vault, 10 min, rotated
# by the kubelet). The Vault Agent Injector adds a sidecar that logs in with that token and keeps a
# 15-minute gateway JWT in /vault/secrets/jwt; the CLIs read it there and fall back to exchanging the
# SA token themselves when the file is missing or about to expire (client/src/agent_client/mint.py).
apiVersion: apps/v1
kind: Deployment
metadata:
  name: ${AGENT}
  namespace: agents
  labels:
    app.kubernetes.io/name: ${AGENT}
    app.kubernetes.io/part-of: mcp-agents
spec:
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: ${AGENT}
  template:
    metadata:
      labels:
        app.kubernetes.io/name: ${AGENT}
        app.kubernetes.io/part-of: mcp-agents
      annotations:
        # kubectl exec / logs target the CLI container, not the injected sidecar
        kubectl.kubernetes.io/default-container: agent
        vault.hashicorp.com/agent-inject: "true"
        vault.hashicorp.com/role: ${AGENT}
        # Log in with the aud=vault projected token below (automount stays off)
        vault.hashicorp.com/agent-service-account-token-volume-name: vault-token
        # After a laptop restart the init container waits for the unseal; retry every 10 s at most, not 5 min
        vault.hashicorp.com/auth-max-backoff: "10s"
        # Same uid/gid as the CLI, so the sidecar can read the 0600 token and the CLI the rendered JWT
        vault.hashicorp.com/agent-run-as-same-user: "true"
        vault.hashicorp.com/agent-run-as-group: "10001"
        vault.hashicorp.com/agent-inject-secret-jwt: identity/oidc/token/mcp-gateway
        vault.hashicorp.com/agent-inject-template-jwt: |
          {{- with secret "identity/oidc/token/mcp-gateway" }}{{ .Data.token }}{{ end -}}
        # The JWT (15 min) has no lease, so Agent re-reads it on a timer (default 5m). Every 10 minutes
        # (with jitter, after about 9) keeps over 5 minutes on the token in the file and the audit log quiet
        vault.hashicorp.com/template-static-secret-render-interval: "10m"
    spec:
      serviceAccountName: ${AGENT}
      automountServiceAccountToken: false # no API-server token; only the Vault-audience one below
      securityContext:
        runAsUser: 10001
        runAsGroup: 10001
        runAsNonRoot: true
        fsGroup: 10001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: agent
          image: ${AGENT_IMAGE}
          imagePullPolicy: Never # imported with k3d image import
          env:
            - {name: AGENT, value: "${AGENT}"}
            - {name: SA_TOKEN_FILE, value: /var/run/secrets/vault/token}
            - {name: JWT_FILE, value: /vault/secrets/jwt} # rendered by the Vault Agent sidecar
            # The CLIs run through kubectl exec; their event lines go to PID 1's stdout, i.e. kubectl logs
            - {name: AGENT_LOG_FILE, value: /proc/1/fd/1}
            - {name: LAB_VAULT_ADDR, value: "http://vault.vault.svc.cluster.local:8200"}
            # agentgateway base URL: MCP (agent-client adds /orders/mcp, /terraform/mcp or /mcp) and LLM (agent-llm; it adds the Anthropic key, the pod sends
            # only its JWT)
            - {name: MCP_GATEWAY_URL, value: "http://agentgateway.gateway.svc.cluster.local:13000"}
            - {name: ANTHROPIC_BASE_URL, value: "http://agentgateway.gateway.svc.cluster.local:13000"}
          resources:
            requests: {cpu: 10m, memory: 64Mi}
            limits: {memory: 256Mi}
          securityContext:
            runAsUser: 10001 # read by agent-run-as-same-user (container level, not the pod's)
            readOnlyRootFilesystem: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
          volumeMounts:
            - {name: vault-token, mountPath: /var/run/secrets/vault, readOnly: true}
            - {name: tmp, mountPath: /tmp}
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
