"""Disposable Orca and spec fixture. All command data synthetic. The Codex probes run the local binary."""

import contextlib
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import time
import uuid
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
WORK = Path(os.environ["BRIDGE_TEST_ROOT"])
STAGE = WORK / "candidate"
PROFILE = WORK / "profile"


def read(p):
    return json.loads(p.read_bytes())


def write(p, v):
    p.write_bytes(json.dumps(v, ensure_ascii=False).encode())


def compile_cs(out, *src, options=()):
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    sp.run(
        [str(csc), "/nologo", "/optimize+", "/out:" + str(out), *options, *map(str, src)],
        cwd=ROOT,
        check=True,
        creationflags=sp.CREATE_NO_WINDOW,
    )


def copy_release(source, folder):
    for n in (
        "binding.json",
        "profile_gate.py",
        "bridge_rules.py",
        "launcher-v2.exe",
        "policy.json",
        "compat.py",
        "local-worker.config.toml",
    ):
        if (source / n).exists():
            shutil.copy2(source / n, folder / n)
    for n in ("runtime", "logs"):
        (folder / n).mkdir(exist_ok=True)


class Host:
    def __init__(self, main, source=STAGE, version="1.4.323"):
        self.path = main / "副本 with spaces"
        self.path.mkdir()
        self.source = source
        copy_release(source, self.path)
        self.here = self.path
        write(self.path / "policy.json", {"mode": "enabled"})
        # All application state here belongs to one disposable fake profile.
        self.profile = main / "profile"
        self.config = self.profile / ".codex"
        self.config.mkdir(parents=True)
        shutil.copy2(PROFILE / ".codex/config.toml", self.config / "config.toml")
        self.cli = self.here / "orca.exe"
        self.exe = self.here / "launcher-v2.exe"
        shutil.copy2(WORK / "orca.exe", self.cli)
        self.binding = read(self.here / "binding.json")
        self.binding["orca"] = str(self.cli)
        write(self.here / "binding.json", self.binding)
        (self.here / "calls").mkdir()
        self.run = "run_fixture_" + uuid.uuid4().hex
        sys.path.insert(0, str(STAGE))
        from compat import isolated_env

        self.env = isolated_env(self.profile, Path(self.binding["codex"]))
        self.env["CODEX_HOME"] = str(self.config)
        self.env.update(
            ORCA_CLI_COMMAND=str(self.cli),
            ORCA_STRUCTURED_SESSION="1",
            ORCA_AGENT_SESSION_ID=str(uuid.uuid4()),
        )
        self.version(version)
        for m, fields in [
            ("run-current", "--full"),
            ("task-list", "--run --full"),
            ("worker-list", "--limit --full"),
            ("worker-start", "--worktree --spec-file --model --agent --effort --run --task-title"),
        ]:
            (self.here / (m + ".help")).write_text(
                "orca orchestration "
                + m
                + "\nUsage: orca orchestration "
                + m
                + " --json --environment "
                + fields
                + "\n",
                "ascii",
            )
        write(self.here / "run-current.json", {"result": {"run": {"id": self.run}}})
        self.workers = []
        self.tasks = []
        self.commands = []
        self.sessions = []
        self.add("local")
        self.add("full")

    def version(self, v):
        self.env["ORCA_APP_VERSION"] = v
        (self.here / "version.txt").write_text(v, "ascii")

    def add(self, kind="local", extra=""):
        template = (ROOT / "skills/orca-codex-orchestrator/references/dispatch.md").read_text("utf8")
        spec = (
            template.split("~~~text\n", 1)[1]
            .split("\n~~~", 1)[0]
            .replace("工具需求：local", "工具需求：" + kind)
            + extra
        )
        task = "task_" + uuid.uuid4().hex
        title = "bridge-" + uuid.uuid4().hex
        i = len(self.tasks)
        file = self.here / ("派单 " + str(i) + ".md")
        file.write_text(spec, "utf8")
        self.commands.append(
            f'& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "{file}" --worktree current --agent codex --model sample-model --effort medium --task-title {title} --json'
        )
        self.tasks.append(
            {"id": task, "run_id": self.run, "spec": spec, "spec_truncated": False, "title": title}
        )
        self.sessions.append(str(uuid.uuid4()))
        self.workers.append(
            {
                "agentTerminalHandle": "structworker_" + str(uuid.uuid4()),
                "workerState": "starting",
                "dispatchStatus": "pending",
                "taskId": task,
                "dispatchId": "ctx_" + uuid.uuid4().hex,
                "runId": self.run,
                "coordinatedFrom": None,
                "projection": {
                    "provider": {"id": "codex"},
                    "host": {"kind": "local", "id": "local"},
                    "role": "worker",
                },
            }
        )
        self.flush()
        return i

    def flush(self):
        write(self.here / "worker-list.json", {"result": {"workers": self.workers}})
        write(self.here / "task-list.json", {"result": {"tasks": self.tasks}})

    def worker(self, i=0):
        return dict(
            self.env,
            ORCA_TERMINAL_HANDLE=self.workers[i]["agentTerminalHandle"],
            ORCA_AGENT_SESSION_ID=self.sessions[i],
        )

    def script(self, cmd, env, raw=b"", args=()):
        t = time.perf_counter()
        p = sp.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                str(self.here / "profile_gate.py"),
                cmd,
                *map(str, args),
            ],
            cwd=self.here,
            capture_output=True,
            input=raw,
            env=env,
            creationflags=sp.CREATE_NO_WINDOW,
            timeout=6,
        )
        if p.returncode or p.stderr:
            raise RuntimeError((p.returncode, p.stderr[:300]))
        return p.stdout.decode("utf8").strip(), round((time.perf_counter() - t) * 1000)

    def hook(self, i=0, override=None):
        payload = {
            "conversationId": "mock-only",
            "hookEventName": "PreToolUse",
            "cwd": str(self.here),
            "toolCall": {"name": "run_command", "args": {"CommandLine": override or self.commands[i]}},
        }
        out, ms = self.script("hook", self.env, json.dumps(payload).encode("utf8"))
        if json.loads(out) != {}:
            raise AssertionError("Hook must remain neutral")
        return ms

    def decide(self, i=0):
        return self.script("decide", self.worker(i), args=[self.binding["codex"]])

    def routes(self):
        return [
            json.loads(line)
            for p in (self.here / "logs").glob("route-*.jsonl")
            for line in p.read_text("ascii").splitlines()
            if line.strip()
        ]

    def calls(self, prefix):
        return len(list((self.here / "calls").glob(prefix + "-*")))

    def stats(self):
        return {
            "cli_versions": self.calls("version"),
            "queries": self.calls("call"),
            "help": self.calls("help"),
            "reasons": [x["reason"] for x in self.routes()],
        }


@contextlib.contextmanager
def executable_dir(prefix, executable):
    """Retry only the disposable image, before tempfile can obscure the first Windows error."""
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=WORK))

    busy = (5, 32)  # Running image or a sharing violation.

    def retry(func, path, first):
        if func is not os.unlink or Path(path).name != executable or first.winerror not in busy:
            raise first
        print(f"Cleanup {executable}: WinError {first.winerror}, retrying", file=sys.stderr)
        for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
            time.sleep(delay)
            try:
                func(path)
                return
            except OSError as exc:
                if exc.winerror not in busy:
                    raise
        raise first

    try:
        yield folder
    finally:
        if sys.version_info >= (3, 12):
            shutil.rmtree(folder, onexc=retry)
        else:
            shutil.rmtree(folder, onerror=lambda func, path, info: retry(func, path, info[1]))


@contextlib.contextmanager
def lab(**kw):
    with executable_dir("fixture-", "orca.exe") as folder:
        yield Host(folder, **kw)
