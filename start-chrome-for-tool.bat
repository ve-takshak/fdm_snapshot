@echo off
rem Starts Chrome with a debugging port, for providers that need a person to pass a site's "Press & Hold" check.
rem Pass the check in this window yourself, leave it open, then start the run (Settings: Use my own Chrome = http://127.0.0.1:9222).
rem Its own profile folder is used (Chrome refuses a debugging port on the everyday profile); it keeps what you pass.
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LocalAppData%\Google\Chrome\Application\chrome.exe"
start "" "%CHROME%" --remote-debugging-port=9222 --user-data-dir="%~dp0data\chrome-profile" https://simplisafe.co.uk/
