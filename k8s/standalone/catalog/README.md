# Model cost catalog

`model-catalog.json` is the `anthropic` provider from agentgateway's own catalog
(`catalog/model-catalog.json` at tag v1.7.0, commit `26f5aebe99a36a037fe54f8080a608aca5547e15`), extracted with:

```bash
jq '{metadata: .metadata, providers: {anthropic: .providers.anthropic}}' catalog/model-catalog.json
```

`scripts/deploy-standalone.sh` loads it into the ConfigMap `agentgateway/agentgateway-model-catalog`, mounted at
`/etc/agentgateway/catalog/` and listed in `config.modelCatalog` (`k8s/standalone/config.yaml`), so the admin UI's
**Costs** page shows these prices. The UI's "Refresh base costs" downloads from GitHub and cannot write a read-only
config; update this file instead and re-run `task deploy:standalone`.
