testsuit, portable edition
==========================

Nothing to install, no administrator right needed: this folder is the whole program, with its own Python.


WHAT TO UNZIP
-------------

All the zips go in the same folder (merge when Windows asks), in this order:

  1. the libraries, part 1: testsuit-deps-ID1-...-part1-of-2.zip
  2. the libraries, part 2: testsuit-deps-ID2-...-part2-of-2.zip
     (two zips to stay under the download limits; without part 2 only tsdata.cmd works: no plots, S3 or filters)
  3. the app: testsuit-VERSION-...-app.zip (testsuit itself, a few MB)

If Windows (SmartScreen) warns about a zip: right-click it, Properties, Unblock, before unzipping.

Recommended: unzip them directly in %APPDATA%
  - type it in the Explorer address bar; usually C:\Users\YOU\AppData\Roaming
  - every zip holds the folder testsuit\install, so this gives %APPDATA%\testsuit\install (this folder)
  - no administrator right needed
  - it sits beside the logs (testsuit.log, tsqd.log) that testsuit keeps in %APPDATA%\testsuit
  - any other folder you can write to works (your Documents, not C:\Program Files): this folder is then its
    testsuit\install, which may be moved anywhere

Delete the folder to remove it.


NEW VERSIONS
------------

  - A new version of testsuit is the app zip alone: delete the app folder here and unzip the new app zip.
  - Unzip it where you unzipped the libraries (%APPDATA% for the recommended folder): its files are under
    testsuit\install too. For a folder of an earlier version, with no testsuit\install, copy the content of the zip's
    testsuit\install into it instead.
  - If it needs other libraries, testsuit.cmd says so and names the zips. Each part has an ID of its own, so it may be
    one part only. (The IDs are in app\deps-needed.txt, and in the files deps-part1-ID1.txt and deps-part2-ID2.txt
    here.)
  - Then unzip the new libraries into a new folder with the app zip (and the other part), and install your plugins
    again.


COMMANDS
--------

  testsuit.cmd               starts the testsuit app (its server and web UI) in the background, with no console
                             window left open, and opens it in the browser
                             - run again, it opens the browser on the running one
                             - while it starts, its window shows the progress
                             - the first start from a new folder can take a minute: Python compiles its modules once
                               and an antivirus scans them, as expected
  testsuit.cmd status        what is running
  testsuit.cmd stop          stops it (or Stop testsuit, on the Configuration tab)
  testsuit.cmd --no-browser  with any argument, it runs in its window instead (Ctrl+C stops it)
  tsdata.cmd --help          the Inspect and Extract tools of the app, from the command line

  - Double-clicked, testsuit.cmd keeps its window open on the error message if it fails.
  - What the server prints is in testsuit-console.log, beside testsuit.log.
  - To run them from any terminal, add this folder to your PATH, or call them by their full path.


CONFIGURATION
-------------

  - testsuit.cmd always reads the testsuit.toml of THIS folder: not the one of %APPDATA%\testsuit, nor one of the folder
    it is started from. --config or the TESTSUIT_CONFIG variable override that.
  - The first time, it gives this folder a testsuit.toml for a personal local use (the exploit mode alone, on this
    machine only), or a copy of the one an earlier version had in %APPDATA%\testsuit.
  - One already here is kept, and an update (the app zip) never replaces it.
  - testsuit-local.toml here is the same file as the first one.
  - Git pull or push failing with "SSL certificate problem: unable to get local issuer certificate" (a company's git
    server): set [git] ssl_backend = "schannel" in testsuit.toml (git then trusts the Windows certificate store, as the
    browsers do), or [git] ssl_ca_info = "<the company's CA>.pem".


SHORTCUT
--------

Run create-shortcut.cmd (no administrator right needed) for a shortcut on the Desktop and in the Start menu.

  - It points to the testsuit.cmd of this folder, wherever it is, and uses the icon testsuit.ico of this folder.
  - The zips ship testsuit_legacy.ico and create-shortcut_legacy.ps1 only. create-shortcut.cmd creates testsuit.ico and
    create-shortcut.ps1 from them when missing, so your customized versions are never overwritten by an update.
  - To pin it to the taskbar: right-click the shortcut on the Desktop, then Pin to taskbar (Show more options first, on
    Windows 11).
  - A folder of your own works too: create-shortcut.cmd C:\somewhere.
  - Run it again if you move this folder.
  - Another way, for the desktop only: right-click testsuit.cmd, Send to, Desktop (create shortcut).


PLUGINS
-------

Plugins (entry points of the testsuit.plugins group) are installed with the Python of this folder:

  python.exe -m pip install <plugin, wheel or git URL>

  - This Python cannot build a package (no setuptools). For a plugin in a source folder:
      1. build its wheel with another Python first (python -m pip wheel . --no-deps -w dist, in that folder);
      2. install the wheel with the python.exe of this folder (give its full path, so that no other Python or venv
         gets it).
  - Installing a new version of testsuit as a new folder does not carry them: install them again in it.


SHARING A CUSTOMIZED FOLDER
---------------------------

To give this folder, customized, to others (your testsuit.toml, testsuit.ico and plugins):

  1. stop testsuit (testsuit.cmd stop);
  2. check that "python.exe -m pip list --editable" lists nothing (an editable install, pip install -e, points to a
     folder of your machine: install the plugin without -e);
  3. check that "python.exe -m pip check" finds no problem;
  4. zip this folder (not %APPDATA%\testsuit, which holds your logs); the __pycache__ folders may be left out.

The others unzip it anywhere and run create-shortcut.cmd, which uses your testsuit.ico.


LICENSE
-------

Licensed under the GNU Affero General Public License v3 or later (LICENSE.txt). Source:
https://github.com/laurentmldev/testsuit
