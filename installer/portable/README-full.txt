testsuit, portable edition
==========================

Nothing to install, no administrator right needed: this folder is the whole program, with its own Python.
It comes in two zips (part1-of-2 and part2-of-2) to stay under the download limits: unzip the first, then the
second in the same folder, merging when Windows asks. Without part 2 only tsdata.cmd works (no plots, S3 or filters).
Keep it anywhere you can write to (your Documents, not C:\Program Files), and delete it to remove it.

  testsuit.cmd               starts the testsuit app (its server and web UI) and opens it in the browser
  testsuit.cmd status        what is running; testsuit.cmd stop stops it
  tsdata.cmd --help          the Inspect and Extract tools of the app, from the command line

The first time, testsuit.cmd gives you a testsuit.toml for a personal local use in %APPDATA%\testsuit\testsuit.toml
(the exploit mode alone, on this machine only); one already there is kept. testsuit-local.toml here is the same file.

To run them from any terminal, add this folder to your PATH, or call them by their full path. For a shortcut on the
desktop, right-click testsuit.cmd, Send to, Desktop (create shortcut).

Plugins (entry points of the testsuit.plugins group) are installed with the Python of this folder:
  python.exe -m pip install <plugin, wheel or git URL>
Installing a new version of testsuit as a new folder does not carry them: install them again in it.

If Windows (SmartScreen) warns about the zip, right-click it, Properties, Unblock, before unzipping.
Licensed under the GNU Affero General Public License v3 or later (LICENSE.txt). Source:
https://github.com/laurentmldev/testsuit
