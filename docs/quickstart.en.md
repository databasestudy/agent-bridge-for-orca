# Windows x64 quick start

[中文](quickstart.md) · [Project home](../README.md) · [Source archive verification (Chinese)](release.md)

Antigravity plans the work and accepts the result in an Orca native ACP session. Orca assigns tasks and returns the results. Codex workers investigate, implement and review. Start with a disposable installation to see what the bridge adds and what rollback keeps.

[Trial](#try-the-default-installation-and-roll-it-back) · [Setup](#connect-a-host) · [Upgrades and migration](#maintain-or-migrate-an-installation) · [Troubleshooting](#troubleshoot) · [Five examples](#from-a-task-brief-to-acceptance)

**Choose the right download.** This trial uses [orca-agent-bridge-source.zip](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-source.zip) or the full public source from [v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1). Verify the named asset with GitHub CLI, compare the ZIP SHA-256 with a trusted record and stop on any mismatch. Extract to a new directory including dot folders. For an existing Windows maintenance record, use the verified portable kit and run `.\Bridge.cmd status` instead. Keep the two installation managers separate.

## Try the default installation and roll it back

Open PowerShell at the root of a complete source copy. Check that you see `bridge.py`, `.antigravity-plugin` and `skills`. Run `python --version` and use Python 3.11 or later. This trial uses the standard library. You can run it without administrator privileges, installed hosts, an account or a model request.

**Paste the entire block once.** It installs the coordinator plugin, its hook and two worker skills into a new temporary profile, then archives and removes them. Leave `$demo` unchanged. The script sets `CODEX_HOME` for this process during the trial and restores its previous value even on error. It leaves the Orca launch command alone and starts no workers.

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $demo = Join-Path ([IO.Path]::GetTempPath()) ("orca-bridge-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $demo | Out-Null
    Write-Output "Trial folder = $demo"
    $saved = $env:CODEX_HOME
    try {
        $env:CODEX_HOME = Join-Path $demo '.codex'
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the initial doctor report' }
        python -B -X utf8 bridge.py install --home "$demo"
        if ($LASTEXITCODE -ne 0) { throw 'Install preview failed' }
        python -B -X utf8 bridge.py install --home "$demo" --apply
        if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the installed files' }
        python -B -X utf8 bridge.py rollback --home "$demo"
        if ($LASTEXITCODE -ne 0) { throw 'Rollback preview failed' }
        python -B -X utf8 bridge.py rollback --home "$demo" --apply
        if ($LASTEXITCODE -ne 0) { throw 'Rollback failed' }
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the final doctor report' }
    } finally {
        $env:CODEX_HOME = $saved
    }
}
~~~

**Check the result.** The three JSON reports should show `installation` moving from `fresh` to `managed` and back to `fresh`, with `blocked` set to `false` each time. Expect `No previous release` in the rollback preview for this first installation. Under the printed `Trial folder`, the active receipt `.orca-agent-bridge/installed.json` should be gone. Its parent still contains `backup` and `archive`. An `UNKNOWN` check can mean host activation remains unverified.

If a step fails, keep the folder and inspect the first error. After a successful trial, if you no longer need the archives, check the printed path in File Explorer and delete only that new trial folder.

## Connect a host

**From here on, `$HOME` is your actual user profile.** The examples below only inspect or preview changes. Start with the diagnostic report and check `$LASTEXITCODE` immediately.

~~~powershell
python -B -X utf8 bridge.py doctor --home "$HOME" --json
~~~

Exit 0 means no known blocker in scope. Check any `WARN` or `UNKNOWN` entries. Exit 1 means a blocker or check failure. Exit 2 means invalid arguments. Use the stable JSON keys even if the messages are in Chinese. For `legacy`, `mixed`, an existing dispatch hook or duplicate skills, follow the migration steps below. Only preview a new installation on a clean profile.

~~~powershell
python -B -X utf8 bridge.py install --home "$HOME"
~~~

| Choose one install option | What you get |
| --- | --- |
| No option | Antigravity coordinator plugin and dispatch hook, plus the Codex worker and review skills |
| `--skills` | All three skills without a hook |
| `--plugin` | Only the coordinator plugin and hook |
| `--with-runtime` | The default bundle plus a Windows launcher in `observe` mode |

Save the original launch command, arguments, settings and rules. Validate your chosen combination in isolation. After checking the paths and obtaining approval, append `--apply` to that same install command. Each profile supports one managed installation. Run the diagnostic again and look for `managed`. Open a new session and check the components you installed in the host UI. Look for the Antigravity coordinator skill, PreToolUse hook and both Codex skills. The hook needs `python` on its PATH. The receipt only confirms files on disk.

Only the runtime requires the local Orca CLI, Node.js in its standard location, npm-installed Codex and the 64-bit .NET Framework 4.x C# compiler. Run `python -B -X utf8 scripts/verify_windows.py` first. Once approved, point Orca's Codex command at the **expanded absolute path** of `$HOME\.codex\orca-agent-bridge\launcher-v2.exe`. Leave standalone Codex and the global PATH unchanged. Observe already authorized new tasks first. Only with separate approval change `mode` in the adjacent `policy.json` to `enabled`. Use `off` to stop routing. Existing sessions keep their settings.

## Maintain or migrate an installation

**Installation with a receipt from `bridge.py`.** Work from the target source version with the original profile. Back up first, wait for workers to finish and pause the plugin. Pick one preview below. The receipt supplies the installed components.

~~~powershell
python -B -X utf8 bridge.py upgrade --home "$HOME"
python -B -X utf8 bridge.py rollback --home "$HOME"
python -B -X utf8 bridge.py uninstall --home "$HOME"
~~~

- `upgrade` uses local source. Without a runtime, an unchanged version and content produce `Already up to date` and no new rollback point. The full bundle rebuilds the runtime.
- `rollback` showing `Restore` selects the linked previous version. **`No previous release` means applying will remove the current installation.** `uninstall` archives and removes the current installation directly, keeping preferences and archives.
- Restore the original command in Orca before removal. After reviewing and approving the preview, append `--apply` only to the chosen operation. Run the diagnostic again. Upgrades and restores keep `off` if the current or restored policy is off. Otherwise the runtime starts in `observe`.

**Legacy launcher or personal hook.** Rehearse with synthetic data first. `Synthetic backup verified` confirms matching sample digests. The temporary backup is deleted on exit. Make a separate backup of your actual installation.

~~~powershell
python -B -X utf8 scripts/migration_demo.py --verify-backup
~~~

Save and verify the original command and arguments, policy, hooks, shared skills and personal rules. Rehearse restoration in a separate copy. Once approved, wait for workers to stop, then isolate conflicting components. Keep personal safeguards when separating duplicate dispatch rules. After switching, confirm a single dispatch hook and compare the model, approvals and permissions with native Codex. On failure, pause dispatch, check for an interrupted operation, archive the new components, restore the original files and command and verify their digests.

## Troubleshoot

| Symptom | What to check |
| --- | --- |
| `BLOCKED` or `codex_home` | Check for duplicate skills, old hooks and a conflicting `CODEX_HOME`. The installation expects the target profile's default `.codex`. Keep your existing settings intact |
| `damaged` or a busy file | Preserve the files and compare them with the receipt and backup. Release the file and run the diagnostic again. Never delete the receipt to force installation |
| No logs or full tools retained | The default bundle has no launcher. For a runtime, check the command, `DEGRADED.txt` and `logs/route-*.jsonl`. `would-local` is an observation. `matched-local` is a routing decision. Avoid redispatching to change tools |
| Rejected task or missing receipt | Check the original Task and Dispatch before retrying. Verify the five sections, absolute path, model and effort |

If `operation.lock`, `operation.json` or `stage-*` remains, confirm all maintenance processes have stopped and preserve a separate copy before previewing recovery on the original profile.

~~~powershell
python -B -X utf8 bridge.py recover --home "$HOME"
~~~

`Reverse` shows the direction for undoing completed moves. `Pending` means the move has yet to happen. For `All moves complete`, check the final receipt first. With `No usable journal`, preserve the files. A lock alone cannot show progress. Recovery is read-only and rejects `--apply`. Never delete locks automatically or rerun an upgrade blindly.

## From a task brief to acceptance

The examples use an imaginary Python project. Replace its paths, baseline and assertions with your own. Save one five-section brief per local UTF-8 `.md` or `.txt` file, up to 128 KiB. **Keep the Chinese headings, field names and boundary rules verbatim.** The parser expects them. The sections define limits, required skills, behavior, files and acceptance. The boundary prohibits recursive orchestration and delegation. `无` means no additional skill. The local capabilities are text, source and tests. Use `工具需求：full` for network, image, browser or MCP work and whenever the tools are uncertain. The flag `--environment local` selects the Orca host independently of the tool preset.

Run this helper at the Bridge source root. It prints flags only. Replace `MODEL_ID` with an approved model. L0 through L3 map to low, medium, high and xhigh. Generate a fresh title for each local candidate, including retries.

~~~powershell
python -B -X utf8 skills/orca-codex-orchestrator/scripts/pick_codex_flags.py L1 --model MODEL_ID --local-title
~~~

**The following template starts real work and may incur charges. Keep it out of the trial.** Get user approval for the platform, model, tools, task count, time limit and cost. In the Orca native ACP session, the coordinator must confirm the current Run and target worktree. Replace `ABSOLUTE_SPEC_PATH` with a literal absolute local path. Paste the model, effort and title from the helper. Submit one command per `run_command` in the target workspace.

~~~text
& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "ABSOLUTE_SPEC_PATH" --worktree current --agent codex --model MODEL_ID --effort medium --task-title TASK_TITLE --json
~~~

### 1. Local implementation

~~~text
【执行边界】
任务类型：IMPLEMENTATION
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。Preserve edits. Do not commit. Follow the preamble for ask and worker_done.
【本任务须激活 SKILL】
无
【接口契约与需求】
Fix the exception in total([]). Return integer 0 for an empty list and keep nonempty sums unchanged.
【目标文件】
Edit only totals.py and tests/test_totals.py. Stop and report any pre-existing changes against the agreed HEAD.
【验收命令与自检闭环】
Add the empty-list regression. Run python -m unittest discover -s tests -p test_totals.py and show the expected failure before the smallest fix. Rerun with negative and nonempty inputs. Stop after two self-check rounds. Report exit codes and coverage gaps.
~~~

### 2. Full tools

~~~text
【执行边界】
任务类型：READONLY
工具需求：full
能力范围：浏览器
禁止递归编排，禁止委派或派单。Read only. Write no files. Follow the preamble for ask and worker_done.
【本任务须激活 SKILL】
无
【接口契约与需求】
Use the approved browser to inspect the empty-cart message in a local static preview. Do not sign in, submit forms or visit external sites.
【目标文件】
Inspect only preview/cart.html and its rendered contents.
【验收命令】
Check that the message is visible without overlap at widths of 375 and 1280 pixels. Return observations in text or report a blocker if the file cannot be opened.
~~~

### 3. Run the pair concurrently

Confirm that the static preview in example 2 is independent of example 1. The coordinator can issue both in the same Run without waiting for the first to finish. Track each title, Task and Dispatch. Match replies by ID, regardless of arrival order. Example 1 qualifies for fewer tools only with the runtime enabled, a current worktree, matching declarations and successful checks. Example 2 keeps full tools. Neither choice changes permissions or enforces network isolation. For overlapping edits, run in sequence or isolate changes with `--worktree new-child --name CHILD_NAME`. Child worktrees retain full tools.

### 4. Independent review

After implementation, start a fresh read-only session in the worktree containing the uncommitted changes.

~~~text
【执行边界】
任务类型：INDEPENDENT_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。New read-only session. No edits. Follow the preamble for ask and worker_done.
【本任务须激活 SKILL】
无
【接口契约与需求】
Independently check that an empty list returns integer 0 and nonempty behavior is unchanged. Determine whether the regression would fail on the old code.
【目标文件】
Review only totals.py and tests/test_totals.py against the clean starting HEAD. Include staged, unstaged and new files.
【验收命令】
Inspect git status --short, git diff HEAD and the full contents of new files. Return APPROVE, REQUEST_CHANGES or BLOCKED with finding IDs, severity, lines, impact, evidence and gaps.
~~~

### 5. Targeted re-review

Suppose the reviewer raised R1. Once the implementer addresses it, open a new read-only session with the original finding and updated scope.

~~~text
【执行边界】
任务类型：RE_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。New read-only session. No edits. Follow the preamble for ask and worker_done.
【本任务须激活 SKILL】
无
【接口契约与需求】
Recheck R1 only. The old empty-list assertion accepted False. Verify that the fix and test distinguish integer 0 from False and check the effect on negative inputs.
【目标文件】
Only inspect totals.py and tests/test_totals.py from the original HEAD to the working tree, including new content.
【验收命令】
Compare R1 with the revised assertions and adjacent cases. Report resolved, unresolved or insufficient evidence, lines, gaps and an overall APPROVE, REQUEST_CHANGES or BLOCKED.
~~~

Only workers with a trusted Task and Dispatch preamble send one `worker_done` to the original dispatch. Execution status `succeeded` can accompany a review verdict of `REQUEST_CHANGES`. The coordinator checks the actual diff, exit codes and gaps before final acceptance.
