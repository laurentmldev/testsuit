testsuit data tools (tsdata), portable edition
==============================================

Nothing to install, no administrator right needed: this folder is the whole program, with its own Python.
Keep it anywhere you can write to (your Documents, not C:\Program Files), and delete it to remove it.

  tsdata.cmd --help                          the command, with the files and databases it reads
  tsdata.cmd fields data.csv                 the parameters of a file
  tsdata.cmd inspect data.csv                their statistics
  tsdata.cmd extract data.csv -o out.h5      write them to a new HDF5 or CSV file
  tsdata.cmd sample-config job.yml           a sample job file, for tsdata.cmd extract -c job.yml

To run it from any terminal, add this folder to your PATH (Settings, System, About, Advanced system settings,
Environment variables: the Path of your user), or call it by its full path.

Plugins are installed with the Python of this folder:
  python.exe -m pip install <plugin, wheel or git URL>

If Windows (SmartScreen) warns about the zip, right-click it, Properties, Unblock, before unzipping.
Licensed under the GNU Affero General Public License v3 or later (LICENSE.txt). Source:
https://github.com/laurentmldev/testsuit
