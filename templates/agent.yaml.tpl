# One demo agent pod. It holds only its projected ServiceAccount token (aud=vault, 10 min, rotated
# by the kubelet) and exchanges it with Vault for a 5-minute gateway JWT on every command.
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
