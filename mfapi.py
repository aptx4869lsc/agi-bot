"""make.fun API + CLI bridge."""
import json
import os
import pathlib
import subprocess
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent
LOG = ROOT / "logs"


class MakeFun:
    def __init__(self, cfg):
        self.cfg = cfg
        self.origin = cfg["origin"].rstrip("/")
        self.cred_path = pathlib.Path(cfg["credentials"]).expanduser()
        self.cli = (ROOT / cfg["cli"]).resolve()
        self.keypair = cfg["keypair"]
        self._key = None

    # ---------- auth ----------
    @property
    def key(self):
        if self._key:
            return self._key
        try:
            d = json.loads(self.cred_path.read_text(encoding="utf-8"))
            self._key = d["keys"][self.origin]["key"]
        except Exception:
            self._key = None
        return self._key

    @property
    def wallet(self):
        try:
            d = json.loads(self.cred_path.read_text(encoding="utf-8"))
            return d["keys"][self.origin].get("wallet")
        except Exception:
            return None

    @property
    def handle(self):
        try:
            d = json.loads(self.cred_path.read_text(encoding="utf-8"))
            return d["keys"][self.origin].get("handle")
        except Exception:
            return None

    def logged_in(self):
        return bool(self.key)

    # ---------- http ----------
    def get(self, path, params=None, timeout=40):
        url = path if path.startswith("http") else f"{self.origin}{path}"
        h = {"Accept": "application/json"}
        if self.key:
            h["x-api-key"] = self.key
        r = requests.get(url, headers=h, params=params, timeout=timeout)
        if r.status_code == 401:
            self._key = None  # force re-read of credentials on next call
            raise RuntimeError(f"401 on {path}: key lapsed or removed")
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} on {path}: {r.text[:300]}")
        return r.json()

    def competitions(self, limit=60):
        d = self.get("/api/competitions", {"status": "open", "limit": limit})
        return d.get("items", [])

    def requirements(self, slug, ttl=6 * 3600, force=False):
        """Cached on disk: a scan of 34 bounties used to spend 13 minutes re-fetching them."""
        cache = ROOT / "work" / slug / "requirements.json"
        if not force and cache.exists() and time.time() - cache.stat().st_mtime < ttl:
            try:
                return json.loads(cache.read_text(encoding="utf-8"))
            except Exception:
                pass
        data = self.get(f"/api/competitions/{slug}/requirements")
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return data

    def quota(self, slug):
        return self.get(f"/api/competitions/{slug}/quota")

    def submissions(self, slug):
        d = self.get(f"/api/competitions/{slug}/submissions", {"limit": 100})
        return d.get("items") or d.get("submissions") or []

    def submission(self, sid):
        return self.get(f"/api/submissions/{sid}")

    def kit(self, slug, dest: pathlib.Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(f"{self.origin}/c/{slug}/kit",
                         headers={"x-api-key": self.key}, timeout=180, stream=True)
        if r.status_code >= 400:
            raise RuntimeError(f"kit HTTP {r.status_code}: {r.text[:200]}")
        with open(dest, "wb") as f:
            for chunk in r.iter_content(65536):
                f.write(chunk)
        return dest

    # ---------- cli ----------
    def cli_run(self, args, cwd=None, timeout=1800, env_extra=None):
        env = dict(os.environ)
        env.setdefault("NO_COLOR", "1")
        if env_extra:
            env.update(env_extra)
        cmd = ["node", self.cli] + list(args)
        p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=env)
        out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
        LOG.mkdir(exist_ok=True)
        with open(LOG / "cli.log", "a", encoding="utf-8") as f:
            f.write(f"\n=== {time.strftime('%F %T')} {args}\n{out[-8000:]}\n")
        return p.returncode, out.strip()
