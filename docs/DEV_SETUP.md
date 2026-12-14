# DEV_SETUP.md

Onboarding for the two machine classes defined in ARCHITECTURE §1.4 (ADR-015):

- **Dev hosts:** Windows 11 → WSL 2 distro `Ubuntu-24.04` + Docker Desktop (WSL 2 backend) + Linux Ollama inside WSL. Sections 1–8.
- **Official host:** native Ubuntu 24.04 LTS + Docker Engine + NVIDIA RTX 3060 Laptop. Section 9 (then sections 5, 6 and 8, run natively).

Everything runs in **bash on Linux**. PowerShell, CMD, Git Bash, MSYS2, Cygwin, a Windows Python interpreter, and clones under `/mnt/c/...` are unsupported (§1.4.2). Commands marked *(Windows)* run in an elevated Windows Terminal; every other command runs **inside WSL**.

---

## 1. Windows 11 prerequisites

1. Enable hardware virtualization (Intel VT-x / AMD-V, often called "SVM") in BIOS/UEFI.
2. *(Windows)* Install the distro and keep WSL current:
   ```
   wsl --install -d Ubuntu-24.04
   wsl --update
   wsl --set-default-version 2
   ```
3. *(Windows)* Verify: `wsl -l -v` must list `Ubuntu-24.04` with `VERSION 2`.
4. Open the distro, create your normal (non-root) Linux user when prompted, and check that systemd is running:
   ```bash
   systemctl is-system-running   # expect: running (or degraded)
   ```

## 2. Docker Desktop

1. *(Windows)* Install Docker Desktop for Windows and select **Use the WSL 2 based engine**.
2. Settings → Resources → **WSL Integration** → enable **`Ubuntu-24.04`** → Apply & Restart.
3. **Never** run `apt install docker-ce` or `apt install docker.io` inside WSL. The `docker` CLI inside WSL is provided by the integration.
4. Verify inside WSL:
   ```bash
   docker info --format '{{.OperatingSystem}}'   # must contain: Docker Desktop
   ```

## 3. GPU (only if the laptop has an NVIDIA GPU)

1. *(Windows)* Install **only** the current Windows NVIDIA driver.
2. **Never** install `nvidia-driver-*`, `cuda-drivers` or any Linux display driver inside WSL; it breaks CUDA passthrough.
3. Verify inside WSL:
   ```bash
   nvidia-smi   # must list the GPU
   ```

No NVIDIA GPU: skip this section and work with `--no-llm` + `ReplayLLM` (ROADMAP §10 R2, option 3).

## 4. Ollama inside WSL

1. Install with the official Linux installer **inside the distro** (not Ollama for Windows):
   ```bash
   curl -fsSL https://ollama.com/install.sh | sh
   sudo systemctl enable --now ollama
   ```
   Use the exact Ollama version recorded in `configs/ollama/model.lock` (M1).
2. Pull the base model and build the served model (the Modelfile is committed in M1):
   ```bash
   ollama pull qwen3.5:4b-q4_K_M
   ollama create tdagent-qwen35-4b:v1 -f configs/ollama/Modelfile.tdagent-qwen35-4b
   ```
3. `.env` (section 6) gets `OLLAMA_BASE_URL=http://127.0.0.1:11434`.
4. If `curl http://127.0.0.1:11434/api/version` is refused: `sudo systemctl start ollama`. Persistent failures follow ROADMAP §10 R2.

## 5. Repository

1. Clone on the Linux filesystem only, **never** under `/mnt/c/` (or any `/mnt/<drive>`):
   ```bash
   mkdir -p ~/projects && cd ~/projects && git clone <repo>
   ```
2. Line-ending safety (`.gitattributes` also enforces LF and byte-exact datasets):
   ```bash
   git config --global core.autocrlf false
   git config --global core.eol lf
   ```
3. Open the repo from WSL with VS Code + the **Remote - WSL** extension:
   ```bash
   cd ~/projects/<repo> && code .
   ```
4. Never open datasets (`*.csv`, `*.xlsx`) in Excel, LibreOffice, Notepad or any GUI editor (§7.5.2).

## 6. Python

1. Install uv inside WSL at the version pinned in `pyproject.toml` (`[tool.uv] required-version`):
   ```bash
   curl -LsSf https://astral.sh/uv/0.13.15/install.sh | sh
   uv --version   # must print: uv 0.13.15
   ```
2. Create the exact locked environment (uv downloads the CPython patch from `.python-version`):
   ```bash
   uv sync --all-groups --locked
   ```
3. Create your local settings file and set the role:
   ```bash
   cp .env.example .env
   ```
   Edit `.env`: `TDAGENT_HOST_ROLE=dev` (dev hosts). `.env` is git-ignored and never committed.

## 7. Optional `.wslconfig` (Windows side)

*(Windows)* Create `%UserProfile%\.wslconfig`:
```
[wsl2]
memory=12GB
processors=6
swap=4GB
```
These are the fixed recommended values for 16 GB laptops; teammates with 32 GB use `memory=20GB`. Keep `memory` ≥ 8 GB (§5.9). Apply with *(Windows)* `wsl --shutdown`, then reopen the distro.

## 8. Gate

```bash
bash scripts/check_env.sh
```
must print `ENV OK`. For offline unit-test work (or a dev laptop without an NVIDIA GPU):
```bash
bash scripts/check_env.sh --no-llm
```
must print `ENV OK (no-llm)`. On failure the script prints `FAIL [<CHECK_ID>]: <problem>` and `FIX: <command or section>` and exits with the check number (1–11). Fix that one item and re-run.

## 9. Official host (native Ubuntu 24.04 LTS)

1. **Docker Engine** from Docker's apt repository (not `docker.io`):
   ```bash
   sudo apt-get update && sudo apt-get install -y ca-certificates curl
   sudo install -m 0755 -d /etc/apt/keyrings
   sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
   echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
   sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin
   ```
   Daemon config `/etc/docker/daemon.json` (§5.8):
   `{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"},"live-restore":true}`, then `sudo systemctl restart docker`.
2. **docker group** (root-equivalent; the official machine is single-user):
   ```bash
   sudo usermod -aG docker "$USER"   # log out and back in afterwards
   ```
3. **NVIDIA driver** from Ubuntu `restricted` (version recorded in the fingerprint, frozen at M1):
   ```bash
   sudo ubuntu-drivers install
   ```
4. **GPU mode** (desktop on the iGPU, frees dGPU VRAM for the model):
   ```bash
   sudo prime-select on-demand   # reboot afterwards
   ```
5. **Ollama** (native systemd service) with the override from `configs/ollama/ollama-override.conf` (M1):
   ```bash
   curl -fsSL https://ollama.com/install.sh | sh
   sudo mkdir -p /etc/systemd/system/ollama.service.d
   sudo cp configs/ollama/ollama-override.conf /etc/systemd/system/ollama.service.d/override.conf
   sudo systemctl daemon-reload && sudo systemctl restart ollama
   ```
   Then pull and create the model as in section 4 step 2.
6. **Repo and Python:** sections 5 and 6, natively.
7. **`.env`:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env`: `TDAGENT_HOST_ROLE=official`. Check 11 (`ROLE_CONSISTENCY`) refuses this role on WSL or Docker Desktop.
8. **Gate:** section 8 must print `ENV OK`.
