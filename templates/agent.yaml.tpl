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
            - {name: LAB_VAULT_ADDR, value: "http://vault.vault.svc.cluster.local:8200"}
            - {name: MCP_GATEWAY_URL, value: "http://agentgateway-proxy.agentgateway-system.svc.cluster.local:8080/mcp"}
            # The standalone gateway: LLM (agent-llm; it adds the Anthropic key, the pod sends only its JWT)
            # and MCP (agent-client --gateway standalone)
            - {name: ANTHROPIC_BASE_URL, value: "http://agentgateway.agentgateway.svc.cluster.local:14000"}
            - {name: STANDALONE_MCP_URL, value: "http://agentgateway.agentgateway.svc.cluster.local:14000/mcp"}
            # agent-client's default gateway: controller when the lab deploys it (CONTROLLER=true), else standalone
            - {name: AGENT_GATEWAY, value: "${AGENT_GATEWAY}"}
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
