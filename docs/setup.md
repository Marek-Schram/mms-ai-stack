# Setup (about 30 minutes per machine)

Do the Mac mini first. Each step ends with a check.

## 1. Get the repo and your brain (every machine)
```bash
git clone https://github.com/Marek-Schram/mms-ai-stack.git ~/mms-ai-stack
git clone https://github.com/Marek-Schram/second-brain.git ~/second-brain   # skip if you have it
cd ~/mms-ai-stack && scripts/install.sh
```
Check: `aistack doctor` prints `status: OK`.

If `hostname -s` is not in `config/machines/<machine>.toml`, add it there (and commit), or set `export AISTACK_MACHINE=mac-mini`.

## 2. Hermes (every machine)
```bash
curl -fsSL https://hermesagent.com/install.sh | bash      # installer from the Hermes quickstart (hermes-agent.nousresearch.com points here)
hermes model          # pick "ChatGPT or Codex Subscription", sign in with your Plus account
aistack setup skills                 # copies the skills into Hermes, Claude Code and ~/.agents (Codex, Antigravity)
aistack setup mcp --harness hermes   # paste the printed block into ~/.hermes/config.yaml
aistack setup hermes                 # local Qwen block, only if you want it as default
hermes skills install official/autonomous-ai-agents/antigravity-cli
hermes doctor
```
Check: in Hermes, ask "use brain_search to find my Repel beta status".
Other harnesses: `aistack setup mcp --harness claude-code` (or `codex`, `agy`). Extra servers: `docs/mcp.md`.

## 2b. One agent per project (every machine with Hermes)
```bash
cd ~/mms-ai-stack && git pull
aistack setup skills          # skills every agent can see, in ~/.agents/skills
for a in repel stack apply chapter; do hermes profile install ./agents/$a --alias -y; done
```
Check: `hermes profile list` shows the 4 agents. `repel mcp test aistack` connects.
If the test says `aistack` is not found, the app cannot see your shell PATH. Put the full path from `command -v aistack` into `config/catalog.toml` and run `aistack setup agents` again.

Pick each agent's model once (in the app, or `repel model`). New agents share your ChatGPT sign-in from the main agent.

To change an agent's tools later: edit `config/agents.toml`, run `aistack setup agents`, then `hermes profile update repel --force-config`. `--force-config` resets that agent's model pick unless you set `model` in `agents.toml`.

To add a project: copy a block in `config/agents.toml`, change it, run `aistack setup agents`, then `hermes profile install ./agents/<name> --alias`.

## 3. Plan CLIs (where you want each lane)
```bash
claude        # sign in with Claude Pro (Claude Code)
codex         # sign in with ChatGPT
agy           # sign in with Google AI Pro, once, interactive
```
Check: `aistack doctor -v` shows each lane `ok`.

## 4. Local model (Mac mini only)
Easiest (Hermes 1.0.6, not tested by me): Hermes Desktop, Settings, Providers, Local Models, Install runtime, then download a model. In a terminal: `hermes model`, then Local models. Hermes installs llama.cpp and picks the build for your Mac. Use this for Hermes on the Mac mini itself.

To serve the model to the Zenbook over Tailscale, run your own server instead:
```bash
brew install llama.cpp
export AISTACK_LLAMA_KEY=$(openssl rand -hex 24)   # save it in ~/.hermes/.env too
llama-server -hf <your Qwen3.5 9B GGUF repo> -c 65536 --host 0.0.0.0 --port 8080 --api-key "$AISTACK_LLAMA_KEY"
```
Hermes needs at least 64K context (`-c 65536`). Keep `--api-key` set: newer llama.cpp refuses non-local `--host` with tools when it is missing (Gemini's note, not checked). Bind to the Mac mini's Tailscale IP (`tailscale ip -4`) to keep it off your home network. Set the Mac mini to never sleep, or private jobs wait.

## 5. CLIProxyAPI (Mac mini now, server later)
```bash
brew install cliproxyapi
export AISTACK_PROXY_KEY=$(openssl rand -hex 24)   # also put in ~/.hermes/.env on every machine
aistack proxy config --out ~/.cli-proxy-api/config.yaml
cliproxyapi --help   # find the flag that loads a config file, then start it with ~/.cli-proxy-api/config.yaml
```
Do not run any CLIProxyAPI login command for Claude, Gemini or Antigravity. See `docs/terms.md`.
Check: `aistack proxy check` prints `no plan logins found`.

## 6. Report plan meters (once a day, or when a lane looks full)
```bash
aistack usage report codex --percent 40 --hours-left 3        # from `codex` /status
aistack usage report claude-code --percent 20 --hours-left 4  # from `claude` /usage
aistack usage report gemini-agy --percent 50 --hours-left 40  # from gemini.google.com/usage
```

## 7. Smoke test (every machine)
```bash
scripts/smoke.sh
```
It runs the tests on your real brain, a real search, a privacy check, a route, and a real call to each lane that is up. It writes `smoke-report.txt` (not committed). Send me that file.
