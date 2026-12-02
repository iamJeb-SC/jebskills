@echo off
rem Opens the desk board, served by board.py beside this file on 127.0.0.1.
rem
rem   launch-board.cmd web   show it as a nodeterm web node (the /desk-board command)
rem   launch-board.cmd       open it in the default browser (the Desk board custom agent)
rem
rem Any first argument other than web is ignored, since a custom agent launch may append one.
rem The port is 47821 unless DESKBOARD_PORT names another, which is how a test runs a cold
rem start without touching the board already open. DESKBOARD_NO_OPEN set to anything does the
rem probe and the start and opens nothing, which is how a test runs it without a window.
rem
rem board.py probe decides what answers the port, so this script and board.py serve share one
rem definition of the board: a 200 from the Server header deskboard carrying the exact body
rem board.py serves at /api/identity. A board already answering is reused. Nothing answering
rem starts one with board.py serve --detach in its own minimized console titled "Desk board
rem server", which waits up to 15 seconds for it and prints one line saying how it went.
rem Something else answering, or holding the port on an address that overlaps 127.0.0.1, is
rem reported and nothing is started.
setlocal EnableExtensions DisableDelayedExpansion

set "PORT=47821"
if defined DESKBOARD_PORT set "PORT=%DESKBOARD_PORT%"
rem Checked under delayed expansion, so a value carrying & or a quote is only ever text.
set "BAD="
setlocal EnableDelayedExpansion
if "!PORT!"=="" set "BAD=1"
for /f "delims=0123456789" %%X in ("!PORT!") do set "BAD=1"
if "!PORT:~0,1!"=="0" set "BAD=1"
if not "!PORT:~5!"=="" set "BAD=1"
endlocal & set "BAD=%BAD%"
if defined BAD goto :badport
if %PORT% GTR 65535 goto :badport

set "BOARD_URL=http://localhost:%PORT%/"
set "BOARD_PY=%~dp0board.py"
set "NODETERM_CMD=%APPDATA%\node-terminal\canvas-control\nodeterm.cmd"
set "PYLAUNCHER=py"
if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" set "PYLAUNCHER=%LOCALAPPDATA%\Programs\Python\Launcher\py.exe"

"%PYLAUNCHER%" -X utf8 "%BOARD_PY%" probe --port %PORT%
set "FOUND=%ERRORLEVEL%"
if "%FOUND%"=="0" (
  echo Desk board already answering on %PORT%, reusing it.
  goto :open
)
if "%FOUND%"=="1" goto :stranger
if not "%FOUND%"=="3" (
  >&2 echo board.py probe failed with exit %FOUND%, so nothing was started or opened.
  exit /b 1
)

rem Nothing answers. serve --detach rather than start: start hands the server every handle this
rem script holds, so a Bash tool reading this script's output through a pipe waited for the
rem server to stop. It prints the one line saying how the start went, so this adds none.
"%PYLAUNCHER%" -X utf8 "%BOARD_PY%" serve --port %PORT% --detach
if errorlevel 1 exit /b 1
goto :open

:stranger
>&2 echo Port %PORT% is answered by something that is not the desk board, so nothing was started or opened.
exit /b 1

:badport
>&2 echo DESKBOARD_PORT must be a port number from 1 to 65535.
exit /b 2

:open
if defined DESKBOARD_NO_OPEN (
  echo DESKBOARD_NO_OPEN is set, so nothing was opened.
  exit /b 0
)
if /i not "%~1"=="web" goto :browser
if not defined NODETERM_CANVAS_CONTROL (
  echo No nodeterm canvas control in this terminal, opening the default browser instead.
  goto :browser
)
call "%NODETERM_CMD%" show-web --url "%BOARD_URL%"
if not errorlevel 1 exit /b 0
echo show-web failed, opening the default browser instead.
:browser
start "" "%BOARD_URL%"
exit /b 0
