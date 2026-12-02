MAHAM - BioTime auto sync
1) Save config.json here (copy it from the app: HR > Settings > Auto sync), then fill the two passwords.
2) Double-click install_task.bat (needs Python 3 installed: python.org). It schedules a sync every 15 minutes and runs one now.
3) Check sync.log. Run "python biotime_sync.py --full" to re-pull everything.
Remove with uninstall_task.bat. Do not share config.json (it holds passwords).
