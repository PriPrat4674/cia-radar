"""Saves the app's data into the dataset workbook on GitHub after every change.

The online app's MySQL server starts empty after each restart and is filled from the workbook, so the
workbook in the GitHub repository is the permanent record. Settings come from the [github] secrets:

    [github]
    token = "github_pat_..."              # fine-grained token: this repository only, Contents read and write
    repo = "your-user/cia-radar"
    branch = "main"                       # optional
    path = "data/CIA_Radar_Dataset.xlsx"  # optional

Saving runs in the background a few seconds after the last change, so several quick edits make one commit.
"""
import base64
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

from .exporter import export_workbook
from .timeutil import now_ist

API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


class WorkbookSync:
    def __init__(self, db, token: str, repo: str, branch: str = "main", path: str = "data/CIA_Radar_Dataset.xlsx",
                 delay: float = 3.0):
        self.db, self.token, self.repo, self.branch, self.path, self.delay = db, token, repo, branch, path, delay
        self._timer = None
        self._lock = threading.Lock()
        self.status = {"state": "idle", "at": None, "error": ""}

    # ---- GitHub contents API --------------------------------------------
    def _request(self, method: str, url: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "cia-radar"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and method == "GET":
                return None
            text = exc.read().decode(errors="replace")[:300]
            hint = {401: "The GitHub token is wrong or has expired.",
                    403: "The GitHub token may not write to this repository (it needs Contents: Read and write).",
                    404: "The repository or branch in the [github] secrets was not found.",
                    409: "GitHub reported a conflict; the next change will try again.",
                    422: "GitHub refused the file."}.get(exc.code, "GitHub refused the request.")
            raise GitHubError(f"{hint} ({exc.code}: {text})") from exc

    def _url(self) -> str:
        return f"{API}/repos/{self.repo}/contents/{urllib.parse.quote(self.path)}"

    def latest(self):
        """The workbook as it is now on GitHub (bytes), or None if it is not there."""
        found = self._request("GET", f"{self._url()}?ref={urllib.parse.quote(self.branch)}")
        if not found or found.get("type") != "file":
            return None
        if found.get("content"):
            return base64.b64decode(found["content"])
        raw = urllib.request.Request(found["download_url"], headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(raw, timeout=30) as resp:
            return resp.read()

    def push(self) -> None:
        """Write the current data to the workbook on GitHub (one commit)."""
        content = export_workbook(self.db)
        found = self._request("GET", f"{self._url()}?ref={urllib.parse.quote(self.branch)}")
        body = {"message": f"Save data from the online app ({now_ist():%d %b %Y, %H:%M})",
                "content": base64.b64encode(content).decode(), "branch": self.branch}
        if found and found.get("sha"):
            body["sha"] = found["sha"]
        self._request("PUT", self._url(), body)

    # ---- called after every change --------------------------------------
    def changed(self) -> None:
        """Note a change; the workbook is saved once the edits stop for `delay` seconds."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self.status["state"] = "pending"
            self._timer = threading.Timer(self.delay, self._run)
            self._timer.daemon = True
            self._timer.start()

    def _run(self) -> None:
        try:
            self.push()
            self.status.update(state="saved", at=now_ist(), error="")
        except Exception as exc:          # shown in the sidebar; the next change tries again
            self.status.update(state="failed", at=now_ist(), error=str(exc))

    def flush(self) -> None:
        """Save now if a change is waiting (used by tests and the 'Save now' button)."""
        with self._lock:
            waiting = self._timer is not None and self.status["state"] == "pending"
            if self._timer is not None:
                self._timer.cancel()
        if waiting:
            self._run()
