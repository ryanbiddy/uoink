@echo off
setlocal
set "UOINK_ROOT=%~dp0"
set "UOINK_PYTHON=%UOINK_ROOT%python\python.exe"
if not exist "%UOINK_PYTHON%" set "UOINK_PYTHON=python"
rem Agent subcommands run the agent CLI, as cli\uoink.cmd does. No arguments,
rem helper flags and the helper's own commands (--doctor, rebuild-index, search,
rem clips) still run server.py. Isolation flags may come before the subcommand.
call :first_command %*
if "%UOINK_SEARCH_FLAGS%"=="1" goto agent_cli
for %%C in (tools call has check audit coverage verify-script channels sponsors doctor pack export capture recent queue jobs get repair-captions note import import-list shelves research models status backfill tidy-transcripts cues connect skill serve mcp --text -h --help) do (
    if "%UOINK_COMMAND%"=="%%C" goto agent_cli
)
"%UOINK_PYTHON%" "%UOINK_ROOT%server.py" %*
exit /b %ERRORLEVEL%

:agent_cli
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
"%UOINK_PYTHON%" "%UOINK_ROOT%uoink_cli.py" %*
exit /b %ERRORLEVEL%

:first_command
set "UOINK_COMMAND="
set "UOINK_SEARCH_FLAGS="
:first_command_next
if "%~1"=="--isolated-profile" goto first_command_skip
if "%~1"=="--isolated-port" goto first_command_skip
if "%~1"=="--isolated-from-install-dir" goto first_command_skip
set "UOINK_COMMAND=%~1"
if not "%~1"=="search" exit /b 0
:search_options
shift
if "%~1"=="" exit /b 0
for %%F in (--connected --skip-sponsors --limit --text --offset --shelf --help -h) do (
    if "%~1"=="%%F" set "UOINK_SEARCH_FLAGS=1"
)
goto search_options
:first_command_skip
shift
shift
goto first_command_next
