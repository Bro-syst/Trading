"""Вложения-файлы: хранение в папке рядом с базой и действия операционной системы (буфер обмена, показ в папке).

Файлы лежат на диске в обычных папках `files/<компания>/<дата>_<имя файла>`, чтобы их можно было найти и отправить
и без приложения. В базе хранится только относительный путь, размер и контрольная сумма.
"""
import hashlib
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import quote

MAX_FILE = 100 * 1024 * 1024
INLINE_TYPES = {'application/pdf', 'image/png', 'image/jpeg', 'image/gif', 'image/webp'}
_RESERVED = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_NAMES = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}


class FileError(Exception):
    """Ошибка работы с файлом (текст показывается пользователю)."""


def clean_name(value, fallback='файл', limit=120):
    """Имя файла без путей и символов, запрещённых в Windows; расширение сохраняется."""
    name = os.path.basename(str(value or '').replace('\\', '/'))
    # Символы управления направлением текста (категория Cf) подделывают расширение: «‮fdp.exe» выглядит как «exe.pdf».
    name = ''.join(ch for ch in name if unicodedata.category(ch) != 'Cf')
    name = _RESERVED.sub('_', name).strip(' .')
    if not name:
        name = fallback
    stem, dot, extension = name.rpartition('.')
    if not dot or not stem:
        stem, extension = name, ''
    if stem.lower() in _WINDOWS_NAMES:
        stem = '_' + stem
    extension = extension[:12]
    stem = stem[:max(1, limit - len(extension) - 1)].rstrip(' .') or fallback
    return stem + ('.' + extension if extension else '')


def folder_name(company_name):
    text = ''.join(ch for ch in ' '.join(str(company_name or '').split()) if unicodedata.category(ch) != 'Cf')
    text = _RESERVED.sub('_', text).strip(' .')
    text = text[:60].rstrip(' .') or 'без компании'
    return '_' + text if text.lower() in _WINDOWS_NAMES else text


def guess_mime(name):
    return mimetypes.guess_type(name)[0] or 'application/octet-stream'


def resolve(root, rel_path):
    """Абсолютный путь файла внутри папки вложений; всё, что выходит за её пределы, отклоняется."""
    if not root:
        raise FileError('Папка файлов не настроена')
    base = Path(root).resolve()
    target = (base / rel_path).resolve()
    if base != target and base not in target.parents:
        raise FileError('Недопустимый путь файла')
    return target


def save_upload(root, company_name, date, name, data):
    """Сохраняет файл и возвращает (относительный путь, имя, mime, размер, sha256)."""
    if not data:
        raise FileError('Файл пустой')
    if len(data) > MAX_FILE:
        raise FileError(f'Файл больше {MAX_FILE // (1024 * 1024)} МБ')
    if not root:
        raise FileError('Папка файлов не настроена')
    name = clean_name(name)
    folder = Path(root) / folder_name(company_name)
    folder.mkdir(parents=True, exist_ok=True)
    stem, dot, extension = name.rpartition('.') if '.' in name else (name, '', '')
    attempt = 0
    while True:
        suffix = '' if attempt == 0 else f' ({attempt + 1})'
        candidate = f'{date}_{stem}{suffix}{dot}{extension}'
        path = folder / candidate
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            break
        except FileExistsError:
            attempt += 1
    with os.fdopen(fd, 'wb') as handle:
        handle.write(data)
    return path.relative_to(Path(root)).as_posix(), name, guess_mime(name), len(data), hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- действия операционной системы

def _run(command, *, env=None, stdin=None):
    try:
        result = subprocess.run(command, capture_output=True, timeout=15, env=env, input=stdin)
    except FileNotFoundError:
        return False, f'Не найдена команда {command[0]}'
    except subprocess.TimeoutExpired:
        return False, 'Операционная система не ответила вовремя'
    if result.returncode != 0:
        return False, (result.stderr or b'').decode('utf-8', 'replace').strip()[:300] or f'Код возврата {result.returncode}'
    return True, ''


def copy_to_clipboard(path):
    """Кладёт ФАЙЛ в буфер обмена: потом его можно вставить сочетанием клавиш в чат WhatsApp или Telegram."""
    path = str(path)
    if sys.platform == 'darwin':
        ok, message = _run(['osascript', '-e', 'on run argv', '-e', 'set the clipboard to (POSIX file (item 1 of argv))', '-e', 'end run', path])
    elif sys.platform.startswith('win'):
        ok, message = _run(['powershell', '-NoProfile', '-NonInteractive', '-Command', 'Set-Clipboard -LiteralPath $env:MARKET_FILE'],
                           env={**os.environ, 'MARKET_FILE': path})
    else:
        uri = ('file://' + quote(path) + '\n').encode()
        if shutil.which('wl-copy') and os.environ.get('WAYLAND_DISPLAY'):
            ok, message = _run(['wl-copy', '--type', 'text/uri-list'], stdin=uri)
        elif shutil.which('xclip'):
            ok, message = _run(['xclip', '-selection', 'clipboard', '-t', 'text/uri-list'], stdin=uri)
        else:
            ok, message = False, 'Установите wl-copy (Wayland) или xclip (X11)'
    return {'ok': ok, 'message': 'Файл в буфере обмена: вставьте его в чат (⌘V / Ctrl+V)' if ok else 'Не удалось скопировать файл: ' + message}


def reveal(path):
    """Показывает файл в папке (Finder, Проводник), откуда его можно перетащить в WhatsApp или Telegram."""
    path = str(path)
    if sys.platform == 'darwin':
        ok, message = _run(['open', '-R', path])
    elif sys.platform.startswith('win'):
        ok, message = _run(['explorer', '/select,', path])
        ok = True  # explorer возвращает 1 даже при успехе
    else:
        ok, message = _run(['xdg-open', str(Path(path).parent)])
    return {'ok': ok, 'message': 'Папка с файлом открыта' if ok else 'Не удалось открыть папку: ' + message}


# Открывать из программы можно только документы и изображения: файл приходит из чата, а запуск программы по двойному щелчку
# (.exe, .bat, .js, .lnk, .app, .command и т.п.) недопустим. Остальные типы доступны через «В папке» и «Скачать».
OPENABLE = {'.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.heic', '.bmp', '.txt', '.csv', '.rtf', '.doc', '.docx', '.xls', '.xlsx',
            '.ppt', '.pptx', '.odt', '.ods', '.odp'}


def open_file(path):
    if Path(str(path)).suffix.lower() not in OPENABLE:
        return {'ok': False, 'message': 'Этот тип файла не открывается из программы из соображений безопасности. Нажмите «В папке» или «Скачать».'}
    path = str(path)
    if sys.platform.startswith('win'):
        try:
            os.startfile(path)  # type: ignore[attr-defined]
            ok, message = True, ''
        except OSError as error:
            ok, message = False, str(error)
    else:
        ok, message = _run(['open' if sys.platform == 'darwin' else 'xdg-open', path])
    return {'ok': ok, 'message': 'Файл открыт' if ok else 'Не удалось открыть файл: ' + message}
