# CLIProxyAPI

The config is not stored here because it holds keys. Write it with:

    aistack proxy config --out ~/.cli-proxy-api/config.yaml

It sets up only allowed routes: the local llama.cpp model (alias `local-qwen`) and an optional Gemini API key (`GEMINI_API_KEY`). Why there are no plan logins: `../docs/terms.md`.

Check an existing setup for banned logins:

    aistack proxy check --config ~/.cli-proxy-api/config.yaml
