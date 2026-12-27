# Orca Agent Bridge

[中文](README.md) · [First trial](docs/quickstart.en.md) · [Source verification](docs/release.md) · [Security](SECURITY.md)

Antigravity coordinates work through Orca. Codex carries out scoped work or independent reviews. The optional Windows launcher uses **observe** by default and leaves the complete tool set available. The dispatch hook checks task boundaries. Native approval settings and sandbox permissions still apply.

The source for Windows x64 is publicly available on GitHub under the [MIT license](LICENSE). No GitHub Release or npm package has been published. Updates are not automatic.

The plugin manifest lists version 0.1.0. The maintenance CLI candidate (1.1.1) bundles version 1.1.0 of both the base and the route.

## Windows maintenance kit

The planned tag is `v1.1.1`. No release is available yet. Once published, use the named `orca-agent-bridge-1.1.1-win-x64.zip` asset from [GitHub Releases](https://github.com/databasestudy/agent-bridge-for-orca/releases). The automatic source archives have different contents or packaging. Check the owner, exact tag and reviewed commit first. Verify the immutable release and the downloaded attachment with GitHub CLI before extraction.

~~~powershell
$repo = 'databasestudy/agent-bridge-for-orca'
gh release verify v1.1.1 -R $repo
if ($LASTEXITCODE) { throw 'Release verification failed' }
gh release verify-asset v1.1.1 .\orca-agent-bridge-1.1.1-win-x64.zip -R $repo
if ($LASTEXITCODE) { throw 'Asset verification failed' }
~~~

Check the ZIP against an independently trusted SHA-256 digest. Stop on missing evidence or any mismatch. Extract into a short, new local directory. Keep the original tool, transaction and backups. Run `.\Bridge.cmd status` from the extracted version directory. For diagnostics on a healthy managed 1.1.0 installation, no shutdown or update is required. Switch back to the old directory to undo a tool change. Running `rollback` can revert the base. Online commands take effect immediately. A managed 1.0.x base upgrade requires a separate interactive maintenance window and a normal application shutdown.

During a base upgrade, CLI 1.1.1 uses a shorter staging profile inside the original transaction. This leaves room for the Windows compiler’s temporary resource files. A successful installation on one machine does not establish a universal path limit. If staging fails or a scratch directory already exists, stop and check `Bridge.cmd status`. Preserve the transaction in place. Moving the downloaded ZIP does not change the transaction path.

Maintainers can reproduce all seven assets with `tools/release_assets.py build` and compare the entire directory with `verify`. Both require a trusted `--source-sha256`. Supply the same verified pair of raw CI reports with `--reports` and the exact public checkout with `--commit` for a release review. Missing reports or a null commit identify an incomplete candidate. The [release guide](docs/release.md) lists the checks, packaging scopes and recovery steps.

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
