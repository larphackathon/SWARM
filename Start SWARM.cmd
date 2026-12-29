@echo off
title SWARM
rem Double-click this file to start SWARM. Keep the window open while you use it.
if not exist "%~dp0scripts\auto_swarm_ui.py" (
  echo SWARM is still inside the ZIP file, or files are missing.
  echo Right-click the ZIP, choose "Extract All", and open "Start SWARM" in the new folder.
  echo.
  pause
  exit /b 1
)
rem One block, which Windows reads whole, because an update may replace this file meanwhile.
rem 3 means that this folder is already open, and the script has said so.
(
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Start-SWARM.ps1" %*
  if errorlevel 3 if not errorlevel 4 (
    echo.
    pause
    exit /b 3
  )
  if errorlevel 1 (
    echo.
    echo SWARM did not start. The reason is above.
    pause
    exit /b 1
  )
  exit /b 0
)
