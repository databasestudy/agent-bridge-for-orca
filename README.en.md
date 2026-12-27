# Orca Agent Bridge

[中文](README.md) · [First trial](docs/quickstart.en.md) · [Source verification](docs/release.md) · [Security](SECURITY.md)

Antigravity coordinates work through Orca. Codex carries out scoped work or independent reviews. The optional Windows launcher uses **observe** by default and leaves the complete tool set available. The dispatch hook checks task boundaries. Native approval settings and sandbox permissions still apply.

The [Windows x64 maintenance CLI v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) ships with base and route **1.1.0**. The plugin manifest stays at **0.1.0**. The source is available under the [MIT license](LICENSE). There is no npm release or automatic updater.

## Windows maintenance kit

For an existing managed installation, download [orca-agent-bridge-1.1.1-win-x64.zip](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-win-x64.zip). The automatic GitHub source archives are for source browsing. The kit requires Python 3.12 with the Windows launcher, Node.js 18+ and the .NET Framework 4.x compiler.

Check the [release commit](https://github.com/databasestudy/agent-bridge-for-orca/commit/03c049c592740b28e030a7c5c1cdd6cef8e18205) `03c049c592740b28e030a7c5c1cdd6cef8e18205` and the ZIP digest against a trusted record. In the download folder, run the following PowerShell block with a GitHub CLI that supports release verification.

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $repo = 'databasestudy/agent-bridge-for-orca'
    $tag = 'v1.1.1'
    $zip = Join-Path (Get-Location).Path 'orca-agent-bridge-1.1.1-win-x64.zip'
    $expected = '35f992864b06f4e998ba22e0c220c54f00c8e241bec44192a4422ef875da6025'
    gh release verify $tag -R $repo
    if ($LASTEXITCODE) { throw 'Release verification failed' }
    gh release verify-asset $tag $zip -R $repo
    if ($LASTEXITCODE) { throw 'Asset verification failed' }
    $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
    if ($actual -ne $expected) { throw 'Wrong ZIP' }
    'verified'
}
~~~

Stop unless the last line reads `verified`. Extract to a new, short local path. Keep the old directory, transaction and backups. In the extracted version directory run `.\Bridge.cmd status`. A healthy managed 1.1.0 installation needs no shutdown or update for diagnostics. Return to the old tool directory to switch back. Running `rollback` can revert the base. Upgrading a managed 1.0.0 or 1.0.1 base requires a maintenance window and a normal application shutdown.

The manifest retains the build-time label `candidate`. Some bundled documents also predate publication. Use the [immutable release](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) and its GitHub attestation to verify the published files.

During a base upgrade, CLI 1.1.1 uses a shorter staging profile inside the original transaction. This leaves room for the Windows compiler’s temporary resource files. A successful installation on one machine does not establish a universal path limit. If staging fails or a scratch directory already exists, stop and check `Bridge.cmd status`. Preserve the transaction in place. Moving the downloaded ZIP does not change the transaction path.

Maintainers can reproduce all seven assets with `tools/release_assets.py build` and compare the entire directory with `verify`. Both require a trusted `--source-sha256`. For a byte-for-byte rebuild, check out the tagged commit, supply the same two verified raw reports with `--reports` and pass the full commit ID to `--commit`. The public summary alone cannot reproduce those inputs. Missing reports or a null commit identify an incomplete candidate. The [release guide](docs/release.md) lists the checks, packaging scopes and recovery steps.

## Choose a starting point

- For a first trial, use the [disposable profile walkthrough](docs/quickstart.en.md). The core ZIP covers the plugin, skills, hook and optional runtime. It does not contain the separate maintenance CLI.
- For a managed Windows installation, use the verified portable CLI and run `Bridge.cmd status`. This is a read-only check. A newer diagnostic CLI does not require a base update.
- For a custom installation, stop if ownership is unclear. Keep the existing command, settings, backups and recovery records. Never combine the two installation managers.

## Build the maintenance CLI from source

On Windows x64 with Python 3.12, run these commands from a verified full source tree. Check each exit code before continuing.

```powershell
py -3.12 -I -S -B -X utf8 tools/public_source.py check
py -3.12 -I -S -B -X utf8 tools/test_public_source.py
py -3.12 -I -S -B -X utf8 maintenance/pack_cli.py
```

The builder reconstructs a pinned [compatibility archive](compat/legacy-1.0.0/README.md) with a public history note. Existing transactions retain separate original digests. Keep the original transaction directory and matching recovery tool. Output stays under `dist/`. Verify the full package hash against an independent trusted record. The CLI cannot validate publisher identity by itself.

For a compatible route, existing Worker sessions retain their selection. Online commands take immediate effect without another prompt. Base changes need a separate interactive Windows terminal and a maintenance window. Stop on unexpected drift. See [component compatibility](docs/compatibility.md), [recovery](docs/rollback.md) and [contribution guidelines](CONTRIBUTING.md).

No external host, account or model is included.
