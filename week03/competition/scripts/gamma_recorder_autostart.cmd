@echo off
rem Start the Polymarket Gamma recorder after a Windows logon (a reboot stopped it on 2026-11-13 02:54 KST).
rem Read-only public polling of gamma-api.polymarket.com; it never touches NH and never orders.
rem
rem The collector.lock is an OS lock released when a process dies: never delete it. A second start fails while one runs.
rem Markets of the earlier run are restored from markets.json; run "recover-markets" once if an old recorder lost some.
rem
rem Register (operator decision, run once in an elevated prompt; adjust the two paths):
rem   schtasks /Create /TN "NH Gamma recorder" /SC ONLOGON /DELAY 0002:00 /TR "D:\PycharmProjects\nh-h3-runtime\gamma_recorder_autostart.cmd"
rem Remove:
rem   schtasks /Delete /TN "NH Gamma recorder" /F

set CODE=D:\PycharmProjects\nh-h3-runtime\b5a523d
set PY=D:\PycharmProjects\nhrestapipionner\.claude\worktrees\quantharness-llm-spread-strategy-f3c35e\week04\.venv\Scripts\python.exe
set OUT=D:\PycharmProjects\nh-polymarket-gamma

cd /d "%CODE%"
"%PY%" -X utf8 -u -m week03.competition.research.gamma_collector run --out "%OUT%" >> "%OUT%\collector_autostart.out.log" 2>> "%OUT%\collector_autostart.err.log"
