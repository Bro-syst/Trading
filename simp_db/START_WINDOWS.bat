@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (
  py -3 server.py %*
  goto :done
)
where python >nul 2>nul && (
  python server.py %*
  goto :done
)
echo Не найден Python. Установите Python 3.9 или новее с https://www.python.org/downloads/ и отметьте Add Python to PATH.
:done
pause
