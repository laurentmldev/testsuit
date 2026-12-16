# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.


import argparse
import sys,os,re

from testsuit.exploit.mexploit.mexploit import mexploit
from testsuit.datatools.plotBackends import plot_backend_names
from testsuit.datatools.DataFileMgrs.AFileMgr import enable_pandas_display_helpers
from testsuit import misc

# clearer messages in HTML report (pytest syscap)
logConfig=misc.logger.DEFAULT_CONFIG_CONSOLE_ONLY
logConfig["consoleFormat"]="%(message)s"
misc.logger.create_logger("mexploit",config=logConfig)

## check if the given file is accessible
def _isInputReadable(f):
    if not os.access(f,os.R_OK):
        misc.logger.get_logger().error(f"{f} does not exist or is not reachable")
        sys.exit(1)

    return f

# override the parsing error message using logger
class _HelpParser(argparse.ArgumentParser):
    def error(self, message):
        misc.logger.get_logger().error("Input Arguments Error : "+message)
        sys.exit(1)

    
## the main function
from testsuit.misc.files import explain_path_error


def main():
    # mxp describe | lint | utest | edit | vscode: tools helping to write scenarios (see mxp_tools.py)
    from testsuit.cli import mxp_tools
    if len(sys.argv) > 1 and sys.argv[1] in mxp_tools.SUBCOMMANDS:
        sys.exit(mxp_tools.main(sys.argv[1:]))

    enable_pandas_display_helpers()
    parser = _HelpParser(description=
    """ Run mexploit (Master eXPloit) analysis using given configurations.
    
    Note: any argument not listed hereunder will be forwarded to pytest. Run pytest -h for further details.
    
    Another note: this tool is called by exploit_runner.py to execute M-Exploit analysis as a separate process.

    To write and test scenarios: 'mxp describe', 'mxp lint', 'mxp utest', and 'mxp vscode' (each with -h); the web UI is the 'testsuit' command.

    
    Return 1 if something went wrong, 0 otherwise
    """,
    formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('scenario_folder', help="folder containing criteria to be run",type=_isInputReadable)
    parser.add_argument('data_folders', nargs='+', help="folder(s) containing data files to analyse (HDF5 typically)",type=_isInputReadable)
    parser.add_argument('-o',"--output_folder", default="./mexploit_result", help="Path where to store analysis results and logs")
    parser.add_argument('-t',"--title", help="Title of the analysis")
    parser.add_argument('-d',"--debug",action='store_true', default=False, help="Show debug messages")
    parser.add_argument('-f',"--force",action='store_true', default=False, help="Remove existing results folder")
    parser.add_argument("--minDate",nargs="?", help="Keep only data after given minDate. Example='2027/06/11 12:32:45.012'")
    parser.add_argument("--maxDate",nargs="?", help="Keep only data before given maxDate. Example='2027/06/11 12:34:49.654'")
    parser.add_argument("--shiftDateSec",nargs="?", help="Shift dates of loaded params from given amount of seconds")
    parser.add_argument("--shiftDateRegex",nargs="?", help="Apply 'shiftDateSec' only to params matching given <file_name_regex>::<param_name_regex>")
    parser.add_argument("--param-cache",help="Memory limit of the params kept for the next checks of the run: a size (2GB), a share of the machine memory in use (90%%), or none. Past it the least recently used are dropped (loaded again if needed). Default: exploit.param_cache of testsuit.toml, else 90%%")
    parser.add_argument("--max-runs",help="Criteria runs at once on this machine, whoever started them, the others queued: a number, auto (half the CPU cores) or none. Default: exploit.max_runs of testsuit.toml, else auto")
    parser.add_argument("--plot-backend",choices=plot_backend_names(),help="Plot backend of the figures, unless set by a criterion's rendering_engine (default: plotly, or PLOT_RENDERING_BACKEND environment variable)")
    parser.add_argument("--figure-format",help="Format of the figures, unless set by a criterion's figure_format. matplotlib: svg (default), png. plotly: interactive (default), svg, png")
    args, unknownargs = parser.parse_known_args()

    if not args.title:
        args.title=os.path.basename(args.scenario_folder)

    try:
        rst = mexploit(args.scenario_folder, args.data_folders,args.output_folder,force=args.force,debug=args.debug, pytestargs=unknownargs,
                                                                                                minDate=args.minDate,maxDate=args.maxDate,
                                                                                                shiftDateSec=args.shiftDateSec,shiftDateRegex=args.shiftDateRegex,
                                                                                                plot_backend=args.plot_backend,figure_format=args.figure_format,
                                                                                                param_cache=args.param_cache,max_runs=args.max_runs)
    except OSError as e:
        # Windows: a path too long reads "path not found": tell what to do
        hint = explain_path_error(e)
        if hint:
            print(f"\nERROR: {e}\n{hint}", file=sys.stderr)
            sys.exit(1)
        raise

    if rst!=0:
        print("\nERROR: M-Exploit analysis failed")

        with open(args.output_folder+os.sep+"mexploit.log") as f:
            for line in f.readlines():
                if re.search(r"(fail|FAIL|error|ERROR)",line):
                    print(line)

    sys.exit(rst)


if __name__ == "__main__":
    main()
