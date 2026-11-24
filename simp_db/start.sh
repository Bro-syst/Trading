#!/bin/sh
# Запуск на macOS и Linux: ./start.sh  (параметры передаются серверу, например: ./start.sh --port 9000 --no-browser)
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then exec python3 server.py "$@"; fi
echo "Не найден python3. Установите Python 3.9 или новее: https://www.python.org/downloads/" >&2
exit 1
