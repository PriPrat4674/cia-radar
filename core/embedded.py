"""A private MySQL server for the online app (Streamlit Community Cloud)."""
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

MYSQL_VERSION = "8.4.8"
DOWNLOADS = {
    "x86_64": f"https://cdn.mysql.com/archives/mysql-8.4/mysql-{MYSQL_VERSION}-linux-glibc2.28-x86_64-minimal.tar.xz",
    "aarch64": f"https://cdn.mysql.com/archives/mysql-8.4/mysql-{MYSQL_VERSION}-linux-glibc2.28-aarch64.tar.xz",
}
LIB_DIRS = ["/usr/lib/x86_64-linux-gnu", "/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu",
            "/lib/aarch64-linux-gnu", "/usr/lib64", "/usr/lib", "/lib"]
DEFAULT_PORT = 3307                       # not 3306, so it never clashes with a MySQL already on the computer
_lock = threading.Lock()


class EmbeddedError(RuntimeError):
    """The built-in MySQL server could not be started; `detail` has the server's own log."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


def _home(config) -> Path:
    return Path(config.get("home") or Path.home() / ".cia_radar_mysql")


def _download(home: Path) -> Path:
    """Fetch and unpack the MySQL server for this Linux machine; returns its folder."""
    url = DOWNLOADS.get(platform.machine())
    if url is None:
        raise EmbeddedError(f"No MySQL download is set up for this machine type ({platform.machine()}).")
    folder = home / Path(url).name.replace(".tar.xz", "")
    if (folder / "bin" / "mysqld").exists():
        return folder
    home.mkdir(parents=True, exist_ok=True)
    archive = home / "mysql.tar.xz"
    urllib.request.urlretrieve(url, archive)
    with tarfile.open(archive) as tar:
        tar.extractall(home, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(home)
    archive.unlink(missing_ok=True)
    return folder


def find_server(config, home: Path) -> Path:
    """The MySQL folder (basedir) to run: given in the secrets, already installed, or downloaded."""
    if config.get("mysqld"):
        return Path(config["mysqld"]).resolve().parent.parent
    installed = shutil.which("mysqld") or next((p for p in ("/opt/homebrew/bin/mysqld", "/usr/local/bin/mysqld",
                                                            "/usr/sbin/mysqld") if Path(p).exists()), None)
    if installed and platform.system() == "Darwin":
        return Path(installed).resolve().parent.parent
    return _download(home)


def _find_lib(name: str):
    return next((Path(d, name) for d in LIB_DIRS if Path(d, name).exists()), None)


def library_env(home: Path) -> dict:
    """Environment for running mysqld on Linux.

    MySQL asks for libaio.so.1, but Debian 13 ships it as libaio.so.1t64 (package libaio1t64),
    so a link with the old name is made in the app's own folder and put on LD_LIBRARY_PATH.
    """
    env = dict(os.environ)
    if platform.system() != "Linux":
        return env
    if _find_lib("libnuma.so.1") is None:
        raise EmbeddedError("MySQL needs the libnuma library: packages.txt must list libnuma1.")
    if _find_lib("libaio.so.1") is not None:
        return env
    found = _find_lib("libaio.so.1t64")
    if found is None:
        raise EmbeddedError("MySQL needs the libaio library: packages.txt must list libaio1t64.")
    libs = home / "lib"
    libs.mkdir(parents=True, exist_ok=True)
    link = libs / "libaio.so.1"
    if not link.is_symlink():
        link.symlink_to(found)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(p for p in (str(libs), env.get("LD_LIBRARY_PATH", "")) if p)
    return env


def _reachable(port: int) -> bool:
    import mysql.connector
    try:
        mysql.connector.connect(host="127.0.0.1", port=port, user="root", password="", connection_timeout=2).close()
        return True
    except Exception:
        return False


def start(config: dict) -> dict:
    """Make sure the built-in server runs; returns the [mysql] settings to connect to it."""
    port = int(config.get("port", DEFAULT_PORT))
    settings = {"host": "127.0.0.1", "port": port, "user": "root", "password": "",
                "database": config.get("database", "cia_radar")}
    with _lock:
        if _reachable(port):                       # already running (e.g. the app reloaded)
            return settings
        home = _home(config)
        base = find_server(config, home)
        mysqld = str(base / "bin" / "mysqld")
        data = home / "data"
        common = ["--no-defaults", f"--basedir={base}", f"--datadir={data}"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            common.append("--user=root")          # MySQL refuses to run as root unless told to
        log = home / "mysqld.log"
        home.mkdir(parents=True, exist_ok=True)
        env = library_env(home)
        if not data.exists():
            done = subprocess.run([mysqld, *common, "--initialize-insecure", f"--log-error={log}"],
                                  capture_output=True, text=True, env=env)
            if done.returncode != 0:
                raise EmbeddedError("The built-in MySQL server could not be set up.", _tail(log) or done.stderr)
        # The socket path must stay short (Unix limit of about 100 characters), so it goes in /tmp.
        socket = Path(tempfile.gettempdir()) / f"cia_radar_{port}.sock"
        errors = home / "mysqld.stderr"            # e.g. a missing library, reported before the log starts
        with open(errors, "w") as err:
            server = subprocess.Popen([mysqld, *common, f"--port={port}", "--bind-address=127.0.0.1",
                                       f"--socket={socket}", f"--pid-file={home / 'mysqld.pid'}",
                                       f"--log-error={log}", "--mysqlx=OFF", "--skip-log-bin",
                                       "--performance-schema=OFF", "--innodb-buffer-pool-size=64M"],
                                      stdout=subprocess.DEVNULL, stderr=err, start_new_session=True, env=env)
        for _ in range(120):
            if _reachable(port):
                return settings
            if server.poll() is not None:          # the server stopped: report its log straight away
                raise EmbeddedError("The built-in MySQL server stopped while starting.",
                                    (_tail(errors) + "\n" + _tail(log)).strip())
            time.sleep(1)
        raise EmbeddedError("The built-in MySQL server did not start in time.", _tail(log))


def _tail(path: Path, lines: int = 25) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def seed_if_empty(db, data_dir: Path, latest_workbook=None) -> str:
    """Load the workbooks into an empty database. Returns what was done, for the log.

    `latest_workbook` (bytes) is the newest saved workbook from GitHub, when the app can fetch it;
    otherwise data/CIA_Radar_Dataset.xlsx from the app's own files is used.
    """
    import io

    from .assignments import apply_import, plan_import
    from .exporter import is_app_saved
    from .importer import import_workbook

    if not db.table("trimesters").empty:
        return "database already has data"
    main = io.BytesIO(latest_workbook) if latest_workbook else data_dir / "CIA_Radar_Dataset.xlsx"
    if not latest_workbook and not Path(main).exists():
        return "no workbook in data/"
    import_workbook(db, main)
    if hasattr(main, "seek"):
        main.seek(0)
    assignments = data_dir / "Assignments_Dataset.xlsx"
    if not is_app_saved(main) and assignments.exists():
        apply_import(db, plan_import(db, assignments))   # first start only: later saves already hold every task
        return "loaded both workbooks"
    return "loaded the saved workbook"
