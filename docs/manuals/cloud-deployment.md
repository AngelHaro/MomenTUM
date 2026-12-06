# Deploy the working Boat backend

> **Historical.** This is how the backend ran at the event: on a Boat sandbox with Verda and Creem credentials, behind a Cloudflare Pages frontend. The sandbox (`bx_uanswcdv`) has expired and the credits are gone; `https://momentum-bp6.pages.dev` still serves the old wizard, pointing at the dead backend. To run MomenTUM today, use [local mode](local-mode.md). The procedure below still applies to anyone with their own Boat, Verda and Creem accounts. Since the event the package moved to `src/momentum/` (`uvicorn momentum.main:app`, `PYTHONPATH=src`).

The verified deployment on 4 December 2026 uses branch `feature/pipeline-optimization` as its baseline. For this sandbox checkout and agent API deploy `new-site-frontend-test-payment-and-API` to a separate instance with its own database. Boat runs FastAPI and keeps the sessions, checkout records and model ZIPs. Cloudflare Pages serves the customer-facing wizard. Updating the backend alone requires no Pages deployment.

| Setting | Verified value |
| --- | --- |
| Existing Boat sandbox | `bx_uanswcdv` |
| Public API and worker callbacks | `https://box-node-aa26a7fc03dc05ec-8000.on.boat.dev`, port 8000 |
| Checkout return destination | `FRONTEND_BASE_URL=https://momentum-bp6.pages.dev` |
| Active release at verification | `/home/user/MomenTUM-release-39262b7` with subsequent patches. The directory suffix predates those patches. |
| Persistent database and archives | `/home/user/MomenTUM/data/verdaforge.db` and `/home/user/MomenTUM/data/runs/` |
| Python environment | `/home/user/MomenTUM/.venv` |
| Verified training configuration | Verda FIN-01, A100 SXM 40 GB, `VERDA_CUDA_IMAGE=24.04.cuda12.9.docker` |

## Deploy this test branch

Create a separate Boat instance for this branch. Set the test-store credentials and Marketplace variables from the repository's `.env.example`, then run:

```sh
.venv/bin/python scripts/deploy_boat.py --branch new-site-frontend-test-payment-and-API --name momentum-newsite-test-api
```

Register the printed webhook URL on the Creem test-store listing. Use that instance's URL for the agent API and as the API origin when building a separate Pages preview. For future updates, substitute this instance's paths, URL and revision in the existing-instance procedure below. The identifiers in the table above belong to the historical deployment.

## 1. Check the existing service

Connect to the **existing sandbox** using your Boat account. Run the shell commands below inside that sandbox. The repository's `scripts/deploy_boat.py` creates a fresh sandbox, on this branch defaults to `new-site-frontend-test-payment-and-API`, and reserves a different public host. Use that script only when deliberately creating a separate environment.

```sh
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/api/v1/workers/warm
python3 - <<'PY'
import sqlite3
db = sqlite3.connect("file:/home/user/MomenTUM/data/verdaforge.db?mode=ro", uri=True)
for row in db.execute("""SELECT run_id, status, json_extract(payload_json, '$.progress.heartbeat')
                         FROM runs WHERE status NOT IN ('completed','failed')"""):
    print(*row)
PY
```

Wait for active runs, queued worker jobs and uploads to finish. A restart releases the warm GPU and clears the in-memory job queue. If an old database row still says training, compare its heartbeat with the worker's active run and the backend process start time before deciding it is stale.

## 2. Stage the exact GitHub revision

Use the full commit SHA reviewed on GitHub. These commands create a separate deployment directory and leave the previous release available for rollback. Run them in the same shell.

```sh
set -eu
umask 077
base=/home/user/MomenTUM
git -C "$base" fetch origin refs/heads/new-site-frontend-test-payment-and-API
revision=$(git -C "$base" rev-parse FETCH_HEAD)
echo "Verify this SHA against the intended GitHub commit: $revision"
release="/home/user/MomenTUM-deploy-$revision"
mkdir "$release"
git -C "$base" archive -o "$release/source.tar" "$revision"
tar -xf "$release/source.tar" -C "$release"
rm "$release/source.tar"
ln -s "$base/data" "$release/data"
ln -s "$base/.venv" "$release/.venv"
export release
```

The deployed Verda client requires the configured CUDA image to be supported by the selected GPU. Verify the supported image before choosing a different chip.

The shared virtual environment applies to this snapshot. If dependencies change, prepare and test a separate environment before switching. Reinstalling packages into the shared environment also changes the rollback environment.

## 3. Preserve configuration and switch releases

The working process has configuration in **three** places: its inherited environment, the file passed to Uvicorn's `--env-file`, and the active working directory's `.env` loaded by application settings. In the verified release the two files are different. Keep the existing env-file path accessible and copy the working directory's private file with mode 0600. Preserve provider credentials for Verda, Keenable, Hugging Face and Creem. Set CREEM_SANDBOX_API_KEY and CREEM_SANDBOX_WEBHOOK_SECRET from the test store; configure the Marketplace test listing as described in README.md. The deployed Keenable client requires its API key. Keep secrets out of Git and terminal output.

Run this after the idle check, in the shell with `release` exported. It captures the actual invocation, backs up SQLite, checks the candidate's imports, starts it with the same configuration, and restores the previous process if the new one fails its health check.

```sh
python3 - <<'PY'
import json, os, signal, sqlite3, subprocess, time
from pathlib import Path
from urllib.request import urlopen

new = Path(os.environ["release"]).resolve()
servers = []
for proc in Path("/proc").glob("[0-9]*"):
    try:
        args = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        if b"momentum.main:app" in args and b"--port" in args and args[args.index(b"--port")+1] == b"8000":
            servers.append((proc, [os.fsdecode(arg) for arg in args]))
    except FileNotFoundError:
        continue
(proc, argv), = servers
old = (proc / "cwd").resolve()
assert old != new and (new / "data").resolve() == (old / "data").resolve()
env = dict(item.split("=", 1) for item in (proc / "environ").read_bytes().decode().split("\0") if item)
candidate_env = {**env, "PYTHONPATH": str(new / "src")}
if (old / ".env").exists():
    private = new / ".env"
    with open(private, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as dst:
        dst.write((old / ".env").read_bytes())
subprocess.run([str(new / ".venv/bin/python"), "-c", "from momentum.main import app"],
               cwd=new, env=candidate_env, check=True)
with sqlite3.connect(old / "data/verdaforge.db") as src, sqlite3.connect(new / "pre-switch.sqlite") as dst:
    os.chmod(new / "pre-switch.sqlite", 0o600)
    src.backup(dst)
warm = json.load(urlopen("http://127.0.0.1:8000/api/v1/workers/warm", timeout=5))["warm_worker"]
assert not warm or (not warm["active_run_id"] and not warm["queued_jobs"])

def start(directory, config):
    with (directory / "uvicorn.log").open("ab") as log:
        return subprocess.Popen(argv, cwd=directory, env=config, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)

os.kill(int(proc.name), signal.SIGTERM)
for _ in range(120):
    if not proc.exists():
        break
    time.sleep(0.25)
else:
    raise RuntimeError("Prior server is still shutting down")
candidate = None
try:
    candidate = start(new, candidate_env)
    for _ in range(60):
        if candidate.poll() is not None:
            break
        try:
            if urlopen("http://127.0.0.1:8000/health", timeout=1).status == 200:
                print("Healthy release:", new, "Previous release:", old)
                break
        except OSError:
            time.sleep(0.25)
    else:
        raise RuntimeError("Startup health check timed out")
    if candidate.poll() is not None:
        raise RuntimeError("New server exited")
except BaseException:
    if candidate is not None and candidate.poll() is None:
        candidate.terminate()
        candidate.wait(timeout=30)
    start(old, env)
    raise
PY
```

For a later rollback, repeat the idle check and switch to the prior code and its saved configuration. Keep the current database and archives. Restoring the pre-switch database would discard sessions and payments recorded since the backup.

## 4. Verify customer delivery

Check the public health endpoint, the Pages wizard, and a known completed download before starting another paid GPU job. A byte-range request verifies ZIP delivery without transferring the full model.

```sh
api=https://box-node-aa26a7fc03dc05ec-8000.on.boat.dev
curl -fsS "$api/health"
curl -fsS https://momentum-bp6.pages.dev/ | grep api-origin
curl -fsS -r 0-3 "$api/api/v1/runs/run_fbe8c04bda/download" | od -An -tx1
```

The verified archive begins with `50 4b 03 04`. To check the payment handoff, open a Creem test checkout and verify the product and price before payment. Use Creem test payment details. GPU callbacks and ZIP downloads use the Boat origin. Download-only training uses the GPU's local disk and uploads the ZIP to Boat. Hosted delivery also needs a valid Verda shared filesystem. A Verda storage quota error at instance creation can still occur for a boot disk even on download-only runs.

## Cloudflare frontend

Boat serves the MomenTUM site (`frontend/site.html` and `frontend/site/`) at `/`. The previous wizard is still at `/wizard` and the Studio at `/studio`. `deploy/pages/` holds the copy for the separate Cloudflare origin: `index.html` is the site with the API origin meta tag, `static/site/` holds its assets, and `wizard.html` is the previous wizard. Rebuild it after editing the site:

```sh
python scripts/build_site.py --pages "${TEST_BOAT_URL:?Set the URL of the test instance}"
```

To publish those assets when intentionally updating the frontend, run the following from the repository root with the project's authenticated Wrangler CLI:

```sh
npx wrangler pages deploy deploy/pages --project-name momentum --branch new-site-frontend-test-payment-and-api
```

The Cloudflare project is named `momentum` and uses `main` as its production deployment label. For a different sandbox, update the API origin in the Pages HTML, set the backend's public and frontend origins, and check checkout return, webhook and GPU callback destinations before accepting traffic.
