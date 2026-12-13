@echo off
setlocal

REM Agenda execução diária no horário informado (padrão 01:00) no Agendador de Tarefas do Windows
set "BASE_DIR=%~dp0"
if "%BASE_DIR:~-1%"=="\" set "BASE_DIR=%BASE_DIR:~0,-1%"

set "HORARIO=%~1"
if "%HORARIO%"=="" set "HORARIO=01:00"

set "TASK_NAME=DisparoFaturamento_Diario"
set "TASK_CMD=\"%BASE_DIR%\run.bat\" --headless"

schtasks /Create /TN "%TASK_NAME%" /TR "%TASK_CMD%" /SC DAILY /ST "%HORARIO%" /F
if errorlevel 1 (
    echo Erro ao criar tarefa agendada. Tente executar como Administrador.
    exit /b 1
)

echo Tarefa '%TASK_NAME%' agendada para todo dia as %HORARIO%!
