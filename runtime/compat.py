"""Version-independent capability checks for the local Orca/Codex launcher. Stdlib only."""

import contextlib
import hashlib
import json
import msvcrt
import os
import queue
import re
import subprocess as sp
import sys
import tempfile
import threading
import time
import tomllib
import uuid
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "compat-cache"
FORMAT = 3
FLAGS = sp.CREATE_NO_WINDOW
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,4}(?:[-+][a-zA-Z0-9.+-]{1,64})?")
CHECKS = (
    "host",
    "worker-start",
    "worker-list",
    "task-list",
    "run-current",
    "native",
    "config",
    "skills",
    "preserved",
)


class Problem(Exception):
    """Only short public reason codes may be recorded."""


def check(ok, code):
    if not ok:
        raise Problem(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(p):
    if p.stat().st_size > 65536:
        raise ValueError("oversize")
    return json.loads(p.read_bytes())


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(raw)
            f.flush()
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.01)
    finally:
        tmp.unlink(missing_ok=True)


def write(path, obj):
    atomic(path, (json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii"))


def remaining(deadline):
    left = deadline - time.monotonic()
    if left < 0.035:
        raise Problem("probe-timeout")
    return left


@contextlib.contextmanager
def mutex(name, until):
    CACHE.mkdir(exist_ok=True)
    with (CACHE / (name + ".lock")).open("a+b") as f:
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= until:
                    raise Problem("probe-busy")
                time.sleep(0.035)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def local_path(p):
    """Ignore relative paths, network shares and command strings."""
    p = Path(p)
    check(
        p.is_absolute()
        and re.fullmatch("[A-Za-z]:", p.drive)
        and not any(x in str(p)[2:] for x in ("\0", "\n", "\r", '"', ":")),
        "path-invalid",
    )
    return p


def registered_prefixes():
    # Ignore the working directory and the caller's PATH. Read persistent installation locations only.
    for hive, name in [
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]:
        try:
            with winreg.OpenKey(hive, name, 0, winreg.KEY_READ) as key:
                for k in ("NPM_CONFIG_PREFIX", "Path"):
                    try:
                        value = winreg.QueryValueEx(key, k)[0]
                    except OSError:
                        continue
                    for part in value.split(";"):
                        p = Path(part.strip(' "'))
                        if k == "Path" and p.name.lower() not in ("npm", "nodejs", "pnpm"):
                            continue
                        if re.fullmatch("[a-zA-Z]:", p.drive) and p.is_absolute() and "%" not in str(p):
                            yield p
        except OSError:
            continue


def npm_roots(bound):
    for p in bound.parents:
        if (
            p.name.lower() == "codex"
            and p.parent.name.lower() == "@openai"
            and p.parent.parent.name.lower() == "node_modules"
        ):
            yield p
            break
    roaming = Path.home() / "AppData/Roaming"
    for p in [roaming / "npm", *registered_prefixes()]:
        yield p / "node_modules/@openai/codex"


def native_candidates(pkg):
    """Yield candidate roots and paths without touching the filesystem."""
    # A moved npm native binary may be nested, hoisted, or shipped inside the main package.
    arch = "arm64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64" else "x64"
    triple = "aarch64-pc-windows-msvc" if arch == "arm64" else "x86_64-pc-windows-msvc"
    rel = "codex-win32-" + arch
    for root in (pkg / "node_modules/@openai" / rel, pkg.parent / rel, pkg):
        for name in (
            Path("vendor") / triple / "bin/codex.exe",
            Path("vendor") / triple / "codex/codex.exe",
            Path("bin/codex.exe"),
        ):
            yield root, root / name


def installed_native(binding):
    bound = local_path(binding["codex"])
    check(bound.name.lower() == "codex.exe", "path-invalid")
    if bound.is_file():
        return bound
    for pkg in dict.fromkeys(npm_roots(bound)):
        try:
            local_path(pkg)
            if (
                read(pkg / "package.json").get("name") != "@openai/codex"
                or not (pkg / "bin/codex.js").is_file()
            ):
                continue
            for root, candidate in native_candidates(pkg):
                if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
                    return local_path(candidate.resolve())
        except (OSError, ValueError, Problem, AttributeError):
            continue
    for parent in (Path.home() / "AppData/Local/Programs/OpenAI/Codex", Path.home() / ".local"):
        exe = parent / "bin/codex.exe"
        if exe.is_file() and exe.resolve().is_relative_to(parent.resolve()):
            return local_path(exe.resolve())
    raise Problem("codex-missing")


def host_cli(binding, env):
    cli = local_path(env.get("ORCA_CLI_COMMAND", ""))
    approved = [
        local_path(binding["orca"]),
        Path.home() / "AppData/Local/Programs/orca/resources/bin/orca.exe",
    ]
    if os.environ.get("ProgramFiles"):
        approved.append(Path(os.environ["ProgramFiles"]) / "Orca/resources/bin/orca.exe")
    check(cli in approved and cli.name.lower() == "orca.exe" and cli.is_file(), "orca-path")
    return cli


def version_of(text):
    v = str(text).strip().removeprefix("v")
    check(VERSION.fullmatch(v), "version-unknown")
    return v


def stat_id(path):
    s = path.stat()
    return (str(path.resolve()).casefold(), s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns, s.st_mtime_ns)


def configured_servers(known, home=None):
    # A partial "-c mcp_servers.name.enabled=false" is invalid if that host lost the transport.
    default = (home or Path.home()) / ".codex"
    custom = os.environ.get("CODEX_HOME") if default == Path.home() / ".codex" else None
    if custom:
        check(local_path(custom).resolve() == default.resolve(), "different-codex-home")
    path = default / "config.toml"
    try:
        raw = path.read_text("utf-8-sig") if path.exists() else ""
        cfg = tomllib.loads(raw).get("mcp_servers", {})
        check(isinstance(cfg, dict), "mcp-config")
        servers = [name for name in known if name in cfg]
        for name in servers:
            t = cfg.get(name, {})
            check(
                sum(isinstance(t.get(k), str) and bool(t[k].strip()) for k in ("command", "url")) == 1,
                "mcp-config",
            )
        return servers
    except (OSError, UnicodeError, ValueError, AttributeError):
        raise Problem("mcp-config")


def check_profile(servers, known):
    check(list(servers) == configured_servers(known), "mcp-config")


def signature(cli, native, ver, opts):
    files = [stat_id(cli), stat_id(native)]
    # Project registration can rewrite the user TOML between PreToolUse and worker startup.
    # Required transports and the preset are validated on every call, independently of caching.
    for p in (cli.parent.parent / "app.asar", *list(npm_roots_first(native))):
        if p.is_file():
            files.append(stat_id(p))
    code = [
        digest((ROOT / name).read_bytes())
        for name in ("compat.py", "profile_gate.py", "bridge_rules.py", "binding.json", "launcher-v2.exe")
    ]
    return digest(
        json.dumps(
            [FORMAT, version_of(ver), sys.version_info[:3], opts, files, code], separators=(",", ":")
        ).encode()
    )


def npm_roots_first(native):
    for p in native.parents:
        if p.name.lower() == "codex" and p.parent.name.lower() == "@openai":
            yield p / "package.json"
            break


def isolated_env(path, native):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "SYSTEMROOT",
            "WINDIR",
            "SYSTEMDRIVE",
            "COMSPEC",
            "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS",
            "OS",
            "PATHEXT",
        )
    }
    (path / "tmp").mkdir(parents=True, exist_ok=True)
    for name in ("CODEX_HOME", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        env[name] = str(path)
    env["TMP"] = env["TEMP"] = str(path / "tmp")
    env["PATH"] = os.pathsep.join([str(Path(os.environ["SYSTEMROOT"]) / "System32"), str(native.parent)])
    return env


def cli_text(args, folder, env, end):
    x = sp.run(
        list(map(str, args)),
        cwd=folder,
        env=env,
        stdin=sp.DEVNULL,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        creationflags=FLAGS,
        timeout=min(0.85, remaining(end)),
        check=False,
    )
    check(x.returncode == 0 and 0 < len(x.stdout) < 262144, "cli-failed")
    return x.stdout.decode("utf8").strip()


def verify_cli(cli, native, ver, tmp, env, end):
    host = version_of(cli_text([cli, "--version"], tmp, env, end))
    check(host == version_of(ver), "host-version-mismatch")
    tests = {
        "worker-start": ["--agent", "--model", "--effort", "--spec-file", "--worktree", "--task-title"],
        "worker-list": ["--limit", "--full"],
        "task-list": ["--full", "--run"],
        "run-current": ["--full"],
    }
    for method, options in tests.items():
        reply = cli_text([cli, "orchestration", method, "--help"], tmp, env, end)
        flags = set(re.findall(r"--[a-zA-Z0-9-]+", reply))
        check(
            "orchestration " + method in reply
            and all(f in flags for f in ["--environment", "--json", *options]),
            "orca-" + method,
        )
    desc = cli_text([native, "--version"], tmp, env, end)
    check(desc.startswith("codex-cli "), "codex-identity")
    return host, version_of(desc.split(" ", 1)[1])


class ProbeJob:
    """A private Windows job for just the disposable child server and descendants."""

    def __init__(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        class Basic(ct.Structure):
            _fields_ = [
                ("process_time", ct.c_int64),
                ("job_time", ct.c_int64),
                ("flags", wt.DWORD),
                ("min_ws", ct.c_size_t),
                ("max_ws", ct.c_size_t),
                ("active", wt.DWORD),
                ("affinity", ct.c_size_t),
                ("priority", wt.DWORD),
                ("schedule", wt.DWORD),
            ]

        class Limits(ct.Structure):
            _fields_ = [("basic", Basic), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

        api = ct.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.argtypes = (ct.c_void_p, wt.LPCWSTR)
        api.CreateJobObjectW.restype = wt.HANDLE
        api.SetInformationJobObject.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
        api.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
        api.CloseHandle.argtypes = (wt.HANDLE,)
        self.api = api
        self.job = api.CreateJobObjectW(None, None)
        check(self.job, "probe-job")
        limits = Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(self.job, 9, ct.byref(limits), ct.sizeof(limits)):
            self.close()
            raise Problem("probe-job")

    def attach(self, proc):
        check(self.api.AssignProcessToJobObject(self.job, int(proc._handle)), "probe-job")

    def close(self):
        if self.job:
            check(self.api.CloseHandle(self.job), "probe-cleanup")
            self.job = None


def server_config(native, opts, folder, servers, end):
    """Read actual effective settings with a disposable home and an inert MCP definition. Never start a thread/turn."""
    env = isolated_env(folder, native)
    stub = folder / "skills/worker-check"
    stub.mkdir(parents=True)
    (stub / "SKILL.md").write_text(
        "---\nname: worker-check\ndescription: Check a local fixture.\n---\n\nNo tasks.\n", "utf8"
    )
    definition = "".join(
        "[mcp_servers."
        + k
        + "]\ncommand = "
        + json.dumps(sys.executable)
        + '\nargs = ["-I", "-S", "-B", "-c", "pass"]\nenabled = true\n'
        for k in servers
    )
    # Only these throwaway homes disable catalog refresh. Don't even inherit user accounts.
    offline = "check_for_update_on_startup = false\n[analytics]\nenabled = false\n[features]\nremote_plugin = false\nplugins = false\n"
    (folder / "config.toml").write_text(offline + definition, "utf8")
    remaining(end)
    signals = queue.Queue(maxsize=32)

    def consume():
        try:
            while True:
                buf = proc.stdout.readline(4194305)
                if not buf or len(buf) > 4194304:
                    break
                signals.put_nowait(buf)
        except (OSError, ValueError, queue.Full):
            pass
        finally:
            with contextlib.suppress(queue.Full):
                signals.put_nowait(None)
            proc.stdout.close()

    reader = threading.Thread(target=consume, daemon=True)

    def call(i, method, params):
        check(method in ("initialize", "initialized", "config/read", "skills/list"), "method")
        obj = {"method": method, "params": params}
        if i is not None:
            obj["id"] = i
        proc.stdin.write((json.dumps(obj) + "\n").encode())
        proc.stdin.flush()
        if i is None:
            return
        while True:
            line = signals.get(timeout=remaining(end))
            check(line, "app-server-eof")
            obj = json.loads(line)
            check(isinstance(obj, dict) and "error" not in obj, "app-server-error")
            if obj.get("id") == i:
                return obj["result"]

    def finish_reader():
        if reader.ident is None:
            proc.stdout.close()
        else:
            reader.join(0.15)
            check(not reader.is_alive(), "probe-cleanup")

    def reap():
        if proc.poll() is None:
            with contextlib.suppress(OSError):  # Job close may already have initiated termination.
                proc.kill()
            proc.wait(0.2)

    job = ProbeJob()
    try:
        proc = sp.Popen(
            [str(native), *opts, "app-server"],
            cwd=folder,
            env=env,
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            creationflags=FLAGS,
        )
    except BaseException:
        job.close()
        raise
    with contextlib.ExitStack() as cleanup:
        # Close the job first, then confirm exit and drain both pipes even if a step fails.
        cleanup.callback(finish_reader)
        cleanup.callback(proc.stdin.close)
        cleanup.callback(reap)
        cleanup.callback(job.close)
        job.attach(proc)
        reader.start()
        hello = call(
            1,
            "initialize",
            {"clientInfo": {"name": "orca_local_compat", "title": "Local launcher check", "version": "1"}},
        )
        check(
            isinstance(hello, dict) and Path(hello.get("codexHome", "")).resolve() == folder.resolve(),
            "isolation",
        )
        call(None, "initialized", {})
        config = call(2, "config/read", {"cwd": str(folder), "includeLayers": False, "excludeOrigins": True})[
            "config"
        ]
        result = call(3, "skills/list", {"cwds": [str(folder)], "forceReload": False})["data"][0]
        check(
            not result["errors"]
            and any(v.get("name") == "worker-check" and v.get("enabled") is True for v in result["skills"]),
            "skills-list",
        )
        proc.stdin.close()
        check(proc.wait(timeout=min(0.45, remaining(end))) == 0, "server-exit")
        return config


def compare(a, b, servers, plugins):
    keys = (
        "approval_policy",
        "sandbox_mode",
        "model",
        "model_reasoning_effort",
        "service_tier",
        "hooks",
        "permissions",
    )
    check(all(k in a and k in b for k in keys), "config-schema")
    changed = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    check(changed <= {"features", "plugins", "mcp_servers", "web_search"}, "protected-drift")
    names = {"apps", "image_generation", "view_image", "browser_use", "in_app_browser"}
    check(all(b["features"].get(k) is False for k in names) and b["web_search"] == "disabled", "tool-options")
    for category, allowed in [("features", names), ("plugins", set(plugins)), ("mcp_servers", set(servers))]:
        aa = a.get(category, {}) or {}
        bb = b.get(category, {}) or {}
        check(all(aa.get(k) == bb.get(k) for k in (aa.keys() | bb.keys()) - allowed), "unrelated-tool-drift")
    for k in servers:
        check(a["mcp_servers"][k]["enabled"] is True and b["mcp_servers"][k]["enabled"] is False, "mcp-flags")
        check({**a["mcp_servers"][k], "enabled": False} == b["mcp_servers"][k], "mcp-drift")
    check(all(b["plugins"][k].get("enabled") is False for k in plugins), "plugin-flags")


def probe(cli, native, ver, opts, servers, plugins, end):
    with tempfile.TemporaryDirectory(prefix="probe-", dir=CACHE) as temp:
        work = Path(temp)
        host, version = verify_cli(cli, native, ver, work, isolated_env(work, native), end)
        normal = server_config(native, [], work / "full", servers, end)
        lean = server_config(native, opts, work / "local", servers, end)
        compare(normal, lean, servers, plugins)
        return {"orca": host, "codex": version, "checks": list(CHECKS)}


def state(key, ver):
    try:
        j = read(CACHE / (key + ".json"))
        check(j["format"] == FORMAT and j["key"] == key, "stale")
        age = time.time() - float(j["checked"])
        if not age >= 0:
            return None
        if j["ok"] is True:
            if j["checks"] == list(CHECKS) and j["orca"] == version_of(ver) and VERSION.fullmatch(j["codex"]):
                return j
        elif j["ok"] is False and age < 120 and re.fullmatch("[a-z0-9-]{1,48}", j["reason"]):
            return j
    except (OSError, TypeError, KeyError, ValueError, Problem, AttributeError):
        pass
    return None


def prune(key):
    try:
        files = sorted(
            (p for p in CACHE.glob("*.json") if re.fullmatch("[0-9a-f]{64}", p.stem)),
            key=lambda x: -x.stat().st_mtime,
        )
        # Keep recent verdicts, including the previous successful version for rollbacks.
        good = 0
        for i, p in enumerate(files):
            if read(p).get("ok") is True:
                good += 1
                if good <= 2:
                    continue
            if p.stem != key and i >= 8:
                p.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass


def certify(key, cli, native, ver, opts, servers, plugins, until):
    info = state(key, ver)
    if info is not None:
        return info, "cached"
    with mutex("probe", until - 0.08):
        info = state(key, ver)
        if info is not None:
            return info, "shared"
        start = time.monotonic()
        try:
            evidence = probe(cli, native, ver, opts, servers, plugins, until)
            check(signature(cli, native, ver, opts) == key, "changed-during-check")
            info = {"ok": True, **evidence}
        except Exception as exc:
            reason = (
                "probe-timeout"
                if isinstance(exc, (sp.TimeoutExpired, queue.Empty, TimeoutError))
                else "probe-failed"
            )
            if isinstance(exc, Problem):
                reason = str(exc)
            info = {"ok": False, "reason": reason}
        info.update(format=FORMAT, key=key, checked=time.time(), ms=round(1000 * (time.monotonic() - start)))
        write(CACHE / (key + ".json"), info)
        prune(key)
        return info, "checked"


def notice(reason, key=""):
    """Persist a local warning and rate-limit the optional desktop indicator. No chat messages."""
    try:
        with mutex("notice", time.monotonic() + 0.09):
            report = ROOT / "DEGRADED.txt"
            if reason is None:
                report.unlink(missing_ok=True)
                return
            if not re.fullmatch(r"[a-z0-9-]{1,56}", reason):
                reason = "compatibility"
            start = time.time()
            token = key[:12] if re.fullmatch("[a-f0-9]{64}", key) else "unknown"
            old = CACHE / "last-notice.json"
            try:
                prior = read(old)
            except (ValueError, OSError):
                prior = {}
            recent = (
                isinstance(prior, dict)
                and prior.get("key") == token
                and 0 <= start - float(prior.get("at", 0)) < 21600
            )
            message = (
                "Orca 轻量 Worker 已保留完整配置，兼容性或派单信息需要核对。\n"
                + "时间 "
                + time.strftime("%Y-%m-%d %H:%M:%S")
                + "\n原因 "
                + reason
                + "\n版本摘要 "
                + token
                + "\n请检查 launcher 目录的日志和版本，勿直接修改缓存或权限。\n"
            )
            atomic(report, message.encode("utf-8-sig"))
            if not recent:
                write(old, {"at": start, "key": token, "reason": reason})
                app = ROOT / "notify.exe"
                if app.is_file():
                    sp.Popen(
                        [str(app)],
                        cwd=ROOT,
                        stdin=sp.DEVNULL,
                        stdout=sp.DEVNULL,
                        stderr=sp.DEVNULL,
                        creationflags=FLAGS,
                    )
    except Exception:
        pass
