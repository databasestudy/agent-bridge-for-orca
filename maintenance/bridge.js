#!/usr/bin/env node
'use strict';

const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

function main(args) {
  const allowed = ['install', 'status', 'update', 'repair', 'rollback', 'uninstall', 'online-update', 'online-rollback', 'rehearse', '--help'];
  const action = args.length === 0 ? '--help' : args[0];
  if (args.length > 1 || !allowed.includes(action)) {
    console.error('参数无效。请单独使用 --help 查看命令。');
    return 2;
  }
  if (process.platform !== 'win32' || process.arch !== 'x64') {
    console.error('此维护包仅适用于 Windows x64。');
    return 2;
  }
  // Do not search the caller's working directory or npm's injected .bin paths.
  for (const [base, relative] of [
    [process.env.SystemRoot, 'py.exe'],
    [process.env.LOCALAPPDATA, 'Programs/Python/Launcher/py.exe'],
  ]) {
    if (!base || !/^[A-Za-z]:[\\/]/.test(base)) continue;
    const launcher = path.join(base, relative);
    if (!fs.existsSync(launcher)) continue;
    const child = spawnSync(launcher, [
      '-3.12', '-I', '-S', '-B', '-X', 'utf8', path.join(__dirname, 'cli.py'), action,
    ], { shell: false, stdio: 'inherit' });
    if (Number.isInteger(child.status)) return child.status;
    console.error('启动维护进程失败或进程中断。请先核对状态。');
    return 4;
  }
  console.error('找不到 Windows Python 启动器，需要 Python 3.12。');
  return 2;
}

process.exitCode = main(process.argv.slice(2));
