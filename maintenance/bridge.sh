#!/usr/bin/env bash
# Run inside Git for Windows. WSL has a separate filesystem and user identity.
set -eu
if [[ ${OSTYPE-} != msys || ! -x /usr/bin/cygpath.exe ]]; then
    echo '此维护包需要 Windows x64 和 Git Bash，不能在 WSL 或 Linux 中运行。' >&2
    exit 2
fi
if (( $# == 0 )); then set -- --help; fi
if (( $# != 1 )); then echo '只接受一个子命令。' >&2; exit 2; fi
case "$1" in
    install|status|update|repair|rollback|uninstall|online-update|online-rollback|rehearse|--help) ;;
    *) echo '参数无效。请单独使用 --help 查看命令。' >&2; exit 2 ;;
esac

here="$(cd -- "$(/usr/bin/dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
for launcher in "${SYSTEMROOT-}/py.exe" "${LOCALAPPDATA-}/Programs/Python/Launcher/py.exe"; do
    [[ "$launcher" == [a-zA-Z]:[\\/]* ]] || continue
    exe="$(/usr/bin/cygpath.exe -u "$launcher")"
    [[ -f "$exe" ]] || continue
    "$exe" -3.12 -I -S -B -X utf8 "$here/cli.py" "$1"
    exit $?
done
echo '找不到 Windows Python 启动器，需要 Python 3.12。' >&2
exit 2
