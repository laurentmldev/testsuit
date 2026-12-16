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


from __future__ import annotations

import os,re
import pandas as pd
from testsuit.misc.logger import get_logger
import concurrent.futures

import threading
from collections.abc import Callable

from testsuit.datatools import datatoolbox
from testsuit.datatools.DataFileMgrs.AFileMgr import AFileMgr
from testsuit.datatools.DataFileMgrs.ADatabaseFileMgr import ADatabaseFileMgr
from testsuit.datatools.DataFileMgrs import formats
from testsuit.plugins import load_plugins
from testsuit.misc.MonitorProgress import MonitorProgress


def _narrowed(bound: float | None, narrower: float | None, pick: Callable) -> float | None:
    """The tighter of two bounds of a window (pick: max for a start, min for an end), None for an open one."""
    if narrower is None:
        return bound
    return narrower if bound is None else pick(bound,narrower)


class FolderParamMgr(AFileMgr):
    """Load parameters from all the data files of a folder (or list of paths), as if they were a single file.

    Each file gets the file manager of its registered format (see formats.py). Field names are
    prefixed by "<file basename>::". Parameters with the same name in several files are merged
    when their time ranges do not overlap (see mergeParams).
    A clock drift given as a parameter name ('shiftDateSec') is loaded here once, then applied
    by each file manager in AFileMgr.finalizeParam().
    """

    def __init__(self, sourceFileOrFolder: str | list, 
             fileIdx: int=0, supportedExtensions: list | None=None,
             minDateSec: float | None=None,maxDateSec: float | None=None,
             shiftDateSec: float | str | pd.DataFrame | None=None,shiftDateRegex: str | None=None,
             shiftDateInverted: bool=False,
             ignoreCorruptedFile: bool=False,
             continueOnError: bool=False) -> None:
        """
        :param sourceFileOrFolder: data file or folder (scanned recursively), or a list of them
        :param fileIdx: see AFileMgr
        :param supportedExtensions: extensions of the files to load (default: all supported formats)
        :param minDateSec, maxDateSec, shiftDateSec, shiftDateRegex, shiftDateInverted: defaults applied
            by findParams/loadParams when the call does not give them (see AFileMgr.findParams)
        :param ignoreCorruptedFile: log files that cannot be opened instead of raising
        :param continueOnError: see AFileMgr
        :raises FileNotFoundError: if a path does not exist or no file has a supported extension
        """
        load_plugins()
        if supportedExtensions is None:
            supportedExtensions=["." + fileExt for fileExt in datatoolbox.SUPPORTED_DATAFILE_EXTENSIONS]

        # Normalize to list internally
        if isinstance(sourceFileOrFolder, list):
            self.__sourcePaths = sourceFileOrFolder
            super().__init__(sourceFileOrFolder[0] if sourceFileOrFolder else "", fileIdx)
        else:
            self.__sourcePaths = [sourceFileOrFolder]
            super().__init__(sourceFileOrFolder, fileIdx)
            
        self.__supportedExtensions=supportedExtensions
        self.__filesList=None
        self.__fileMgrs=[]
        self._ignoreCorruptedFile=ignoreCorruptedFile
        self._continueOnError=continueOnError
        self._buildFilesList()
        self._loadFileMgrs()
        self._minDateSec=minDateSec
        self._maxDateSec=maxDateSec
        self._shiftDateSec=shiftDateSec
        self._shiftDateRegex=shiftDateRegex
        self._shiftDateInverted=shiftDateInverted
        self.__clockDriftDf={}

    def _buildFilesList(self) -> None:
        """Walk over each provided sources, if its a folder, find usable data files based on file extension."""
        self.__filesList=[]
        self.__fileMgrs=[]

        for source_path in self.__sourcePaths:
            if not os.path.exists(source_path):
                raise FileNotFoundError("Provided path not reachable: '"+source_path+"'")
            
            if os.path.isfile(source_path):
                self.__filesList.append(source_path)
            else:
                for root, _subdirs, files in os.walk(source_path):
                    # case-insensitive on both sides ('influxdbV3.yml'), one entry per file
                    # even when several extensions match its name
                    extensions=tuple(ext.lower() for ext in self.getSupportedFileExtensions())
                    for file in files:
                        file = str(file)
                        if file.lower().endswith(extensions):
                            self.__filesList.append(root+os.sep+file)

        if len(self.__filesList)==0:
            raise FileNotFoundError("No file matching provided extensions "+str(self.getSupportedFileExtensions())\
                                                                +" at provided path(s): '"+str(self.__sourcePaths)+"'")

    def _loadFileMgrs(self) -> None:
        """Create the file manager of each file, from the registered formats (see formats.py)."""
        self.__fileMgrs=[]

        fileIdx=0
        corruptedFileErrors={}
        for filename in self.getFilesList():
            try:
                try:
                    fileMgr=formats.create_file_mgr(filename,fileIdx)
                except Exception as e:
                    fileMgr=self._fromCopy(filename,fileIdx,e)
                fileIdx+=1
                                
                fileMgr.setContinueOnError(self._continueOnError)
                
                self.__fileMgrs.append(fileMgr)
                
            except Exception as e:
                import traceback    # the stack goes to the debug log, not to the console of the tools (tsdata draws a progress bar there)
                get_logger().debug("cannot load '%s':\n%s", filename, "".join(traceback.format_stack()))
                corruptedFileErrors[filename]=str(e)
                        
        self.loadErrors=corruptedFileErrors     # the files no loader could read, and why
        if len(corruptedFileErrors)>0:
            errorsStr=""
            for fileName in corruptedFileErrors.keys():
                errorStr=corruptedFileErrors[fileName]
                errorsStr+=f"\n - {fileName}: {errorStr}"
            msg=f"Unable to load {len(corruptedFileErrors)}/{len(self.getFilesList())} file(s): {errorsStr}"
            if self._ignoreCorruptedFile==True:
                get_logger().warning(msg)
            else:
                raise Exception(msg)
        
    def _fromCopy(self, filename: str, fileIdx: int, error: Exception):
        """The file manager of a local copy of a file that cannot be read where it is ([Errno 22] at its first read:
        a cloud client's mounted folder, such as Nextcloud's virtual files on Windows): copied into the cache folder
        of the file sources (remotefiles.mounted_copy). Any other error is raised as it is."""
        from testsuit.remotefiles import mounted_copy, unreadable_in_place
        if not unreadable_in_place(error):
            raise error
        try:
            copy=mounted_copy(filename)
        except Exception as e:
            raise Exception(f"its contents cannot be read ({error}), nor copied ({e}): a cloud client's mounted folder "
                            "that cannot download it? Check that client (paused, signed out, a sync error), or keep "
                            "the folder on this device (Nextcloud: Always keep on this device)") from error
        get_logger().info(f"'{filename}' cannot be read where it is ({error}): read from a local copy, {copy}")
        from testsuit.datatools import dblog
        size=copy.stat().st_size
        dblog.note(f"'{os.path.basename(filename)}' cannot be read where it is (a cloud client's mounted folder?): "
                   f"read from a local copy ({size/1e6:,.1f} MB) in {copy.parent}")
        if not hasattr(self,"copies"):
            self.copies={}
        self.copies[str(copy)]=(filename,size)     # the copy -> (the file, its size): what the page says of it
        return formats.create_file_mgr(str(copy),fileIdx)

    def getFileInfo(self) -> list:
        """See AFileMgr."""
        rst=[]
        for fileMgr in self.getFileMgrs():
            rst+=["File: "+fileMgr.getBaseName()]
        return rst
    
    def getFileType(self) -> str:
        """See AFileMgr."""
        rst=""
        for fileMgr in self.getFileMgrs():
            if len(rst)==0:
                rst=fileMgr.getFileType()
            elif fileMgr.getFileType() not in rst:
                rst+=","+fileMgr.getFileType()
            
        return rst
    
    def getNbEntries(self) -> int | None:
        """Cumulate nb entries of each file."""
        rst=0
        for fileMgr in self.getFileMgrs():
            val=fileMgr.getNbEntries()
            if val is None:
                return None
            rst+=val

        return rst
        
    def hasDatabases(self) -> bool:
        """Whether a database is among the sources (which apply findParams' dbMin/MaxDateSec in their queries)."""
        return any(isinstance(fileMgr,ADatabaseFileMgr) for fileMgr in self.getFileMgrs())

    def getFileMgrs(self) -> list[AFileMgr]:
        """File manager of each file, in the order the files were found."""
        return self.__fileMgrs
    
    def getFieldNames(self) -> list:
        """See AFileMgr."""
        rst=[]
        for fileMgr in self.getFileMgrs():
            fileNameStr=fileMgr.getBaseName()+"::" if len(self.getFileMgrs())>0 else ""
            for fieldName in fileMgr.getFieldNames():
                rst.append(fileNameStr+fieldName)

        return rst
    

    def getFilesList(self) -> list[str]:
        """Paths of the data files found."""
        if self.__filesList is None:
            self._buildFilesList()
        return self.__filesList
    
    def getSupportedFileExtensions(self) -> list[str]:
        return self.__supportedExtensions
    
    def dumpParamsTxt(self,key: str | None=None,
                      item: object=None,
                      depth: int=0,
                      path: str="") -> str:
        """See AFileMgr."""
        rst=""
        for fileMgr in self.getFileMgrs():
            rst+="#### "+fileMgr.getBaseName()+" ####"
            rst+=fileMgr.dumpParamsTxt()
        
        return rst
    
    def mergeParams(self,dfListToMerge: list) -> list:
        """Merge parameters with the same name (ignoring any "file::" prefix) coming from several files.

        A parameter is concatenated to the previous ones (sorted by date, renamed "merged_<name>") only if its
        time range does not overlap theirs; otherwise it is kept apart under the key "<origin>::<name>" and a
        warning is logged. None entries are dropped.
        """

        if len(dfListToMerge)==1: 
            return dfListToMerge
        
        timeranges={}
        mergedDfMap={}
        for df in dfListToMerge:
            if df is None:
                continue
            #get_logger().debug(f"merging {df.name} [ {df.index[0]:.6f}s , {df.index[-1]:.6f}s ] from "+df.origin)
            assert hasattr(df,"name"), "retrieved df has no name"
            assert hasattr(df,"origin"), f"retrieved df '{df.name}' has no origin"
            
            dfparamName=re.sub(".*::","",datatoolbox.getDfName(df))
            
            if dfparamName not in mergedDfMap:
                mergedDfMap[dfparamName]=df
                # keep timeranges to detect segments overlaps
                timeranges[dfparamName]=[{"minDate":df.index[0],"maxDate":df.index[-1]}] if len(df)>0 else []
            elif len(df)==0:
                continue # nothing to merge (and no time range to check)
            else:
                # ensure there is no segment overlap
                overlapOk=True
                for timerange in timeranges[dfparamName]:
                    if df.index[0]>timerange["minDate"] and df.index[0]<timerange["maxDate"]\
                    or df.index[-1]<timerange["maxDate"] and df.index[-1]>timerange["minDate"]:
                        overlapOk=False
                        break
                    
                if overlapOk:
                    mergedDfMap[dfparamName]=pd.concat([mergedDfMap[dfparamName], df]).sort_index()
                    mergedDfMap[dfparamName].origin=self.getFileName()
                    mergedDfMap[dfparamName].name="merged_"+dfparamName                    
                    timeranges[dfparamName].append({"minDate":df.index[0],"maxDate":df.index[-1]})
                    mergedDfMap[dfparamName]=datatoolbox.squeezeData(mergedDfMap[dfparamName])    
                else:
                    get_logger().warning("parameter found in several files and timestamps overlap: '"+datatoolbox.getDfName(df)+"':\n"
                                            +"  Already Found: "+str(timeranges[dfparamName])+f" (from {mergedDfMap[dfparamName].origin})\n"
                                            +"  Newly Found:   "+str({"minDate":df.index[0],"maxDate":df.index[-1]})+f" (from {df.origin})")
                    mergedDfMap[df.origin+"::"+datatoolbox.getDfName(df)]=df

        return list(mergedDfMap.values())

    def _getClockDrift(self,shiftDateSec: float | str | None,
                       monitorProgress: MonitorProgress) -> float | pd.DataFrame | None:
        """Resolve shiftDateSec: a parameter name is loaded (once, then cached) as a DataFrame, other values are returned as is.

        :raises Exception: if the named parameter matches zero or several parameters, or is empty
        """
        # if shiftDateSec is a string, it is considered as a parameter to be loaded.
        if isinstance(shiftDateSec,str):
            shiftDateParamName=shiftDateSec
            if shiftDateParamName not in self.__clockDriftDf:
                try:
                    # do not try to apply shiftDateSec when loading shiftDateSec param ... so we use this _date_processing=False flag  
                    shiftDateDfList=self.findParams(shiftDateParamName,_date_processing=False,silent=True,monitorProgress=monitorProgress)
                    if shiftDateDfList is None:
                        raise Exception(f"Unable to get clock drift data '{shiftDateParamName}' (returned None)")
                    if len(shiftDateDfList)==0:
                        raise Exception(f"No matching param for clock drift data '{shiftDateParamName}'")
                    if len(shiftDateDfList)>1:
                        raise Exception(f"Too many matching params ({len(shiftDateDfList)}) for clock drift data '{shiftDateParamName}', only 1 expected.")
                    if len(shiftDateDfList[0])==0:
                        raise Exception(f"Retrieved clock drift data '{shiftDateParamName}' is empty")
                except Exception as e:
                    raise Exception(f"Error while getting clock drift data '{shiftDateParamName}' : "+str(e))

                self.__clockDriftDf[shiftDateParamName]=shiftDateDfList[0]
                
            return self.__clockDriftDf[shiftDateParamName]
        
        monitorProgress.set_total_items(1)
        monitorProgress.complete_item("litteral clock drift")
        return shiftDateSec

    def _findParamsInFile(self, 
                          fileMgr: AFileMgr, 
                          fileBasenameRegex: str | None, 
                          fileBasenameExcludeRegex: dict,
                          paramPathRegex: str, 
                          indexPathRegex: str | None, 
                          dryRun: bool, 
                          monitorProgress: MonitorProgress,
                          abortEvent: threading.Event | None, 
                          mergeParams: bool, 
                          callback: Callable | None,
                          minDateSec: float | None, 
                          maxDateSec: float | None, 
                          shiftDateSecValue: float | str | pd.DataFrame | None,
                          shiftDateRegex: str | None, 
                          shiftDateInverted: bool | None, 
                          silent: bool,
                          paramSearchRegex: str) -> list:
        """Find params in a single file (designed to be called from a thread pool)."""
        # do not attempt to find param if it does not match our search/exclude patterns
        if (fileBasenameRegex and not re.search(fileBasenameRegex, fileMgr.getBaseName())):
            monitorProgress.complete_n(1)
            return []

        excludeParamsRegex = []
        for fileRegex in fileBasenameExcludeRegex.keys():
            if re.search(fileRegex, fileMgr.getBaseName()):
                excludeParamsRegex += fileBasenameExcludeRegex[fileRegex]

        subMp = monitorProgress.child(f"[{fileMgr.getFileType()}] {fileMgr.getBaseName()}",renameIfExist=True)

        curCb = callback if not mergeParams else None

        curRst = fileMgr.findParams(paramPathRegex, indexPathRegex, dryRun=dryRun,
                                    monitorProgress=subMp,
                                    abortEvent=abortEvent,
                                    excludeParamsRegex=excludeParamsRegex,
                                    minDateSec=minDateSec, maxDateSec=maxDateSec,
                                    shiftDateSec=shiftDateSecValue,
                                    shiftDateRegex=shiftDateRegex,
                                    shiftDateInverted=shiftDateInverted,
                                    silent=silent, callback=curCb)

        if curRst is None:
            raise LookupError(f"Error while finding params matching include regex '{paramSearchRegex}' and exclude regex '{excludeParamsRegex}' in file '"+fileMgr.getFileName()+"'")

        if abortEvent and abortEvent.is_set():
            raise Exception("Received abort event, params scanning interrupted")

        return curRst
    
    def findParams(self, 
                   paramSearchRegex: str | None,
                   indexPathRegex: str | None=None,
                   dryRun: bool=False,
                   monitorProgress: MonitorProgress | None=None,
                   abortEvent: threading.Event | None=None,
                   excludeParamsRegex: list | tuple | str | None=("/timestamp",),
                   minDateSec: float | None=None,
                   maxDateSec: float | None=None,
                   shiftDateSec: float | str | pd.DataFrame | None=None,
                   shiftDateRegex: str | None=None, 
                   shiftDateInverted: bool | None=None,
                   _date_processing: bool=True, 
                   silent: bool=False,
                   callback: Callable | None=None, 
                   mergeParams: bool=True,
                   dbMinDateSec: float | None=None,
                   dbMaxDateSec: float | None=None) -> list:
        """Retrieve params matching provided path regex in each of handled files.
        Params with same name from various files and not overlapping in dates are merged together in a single Dataframe.
        If a callback is provided and mergeParams==True (default), cb is invoked on merged params (but then require to load all the params before invoking the cb).
        
        See AFileMgr for arguments description.
        
        Param regexes might have to parts separated by '::': first part is a regex for file basename, while second part would be parma name regex (general behaviour),
        for ex: 'some_file::some_param'
        
        :param _date_processing (bool): if false, ignore min/max and date shift. (internal usage only)        
        :param dbMinDateSec (float): start of a narrower time window for the databases only (ADatabaseFileMgr), on top
            of min/maxDateSec: they query it, so they send less data. Files ignore it: they are read whole anyway.
        :param dbMaxDateSec (float): end of that window.
        
        :return: a list of Pandas data series matching requested parameters or list of values returned by callback on each loaded param.
        """
        
        if not minDateSec: minDateSec=self._minDateSec if _date_processing else None
        if not maxDateSec: maxDateSec=self._maxDateSec if _date_processing else None
        if shiftDateSec is None: shiftDateSec=self._shiftDateSec if _date_processing else None
        if not shiftDateRegex: shiftDateRegex=self._shiftDateRegex if _date_processing else None
        if not shiftDateInverted: shiftDateInverted=self._shiftDateInverted if _date_processing else None
        
        if paramSearchRegex is None:
            paramSearchRegex=".*"
        
        m=re.match("((.*)::)?(.*)",paramSearchRegex)
        fileBasenameRegex=m.group(2)
        paramPathRegex=m.group(3)
        
        # a list of param regex for each file regex found
        fileBasenameExcludeRegex={}
        
        if excludeParamsRegex:
            if isinstance(excludeParamsRegex,str):
                excludeParamsRegex=[excludeParamsRegex]
                
            for regex in excludeParamsRegex:
                m=re.match("((.*)::)?(.*)",regex)
                fileRegex=m.group(2)
                paramRegex=m.group(3)
                if fileRegex is None: fileRegex=".*"
                if paramRegex is None: paramRegex=".*"
                
                if fileRegex not in fileBasenameExcludeRegex:
                    fileBasenameExcludeRegex[fileRegex]=[]
                fileBasenameExcludeRegex[fileRegex].append(paramRegex)
                     
        # either df list, or callbacks results
        resultList=[]
   
        nbSteps= len(self.getFileMgrs())
        if shiftDateSec: nbSteps+=1 # + 1 for _getClockDrift
        if mergeParams and callback: nbSteps+=1 # if mergeParams, callback is invoked here after merging
        
        monitorProgress.set_total_items(nbSteps) 
        shiftDateSecValue=self._getClockDrift(shiftDateSec,monitorProgress.child("_getClockDrift")) if shiftDateSec else None
        
        # files are scanned in parallel; results are collected in file order so the output order is deterministic
        with concurrent.futures.ThreadPoolExecutor() as executor:
            futures = [
                executor.submit(
                    self._findParamsInFile,
                    fileMgr,
                    fileBasenameRegex=fileBasenameRegex,
                    fileBasenameExcludeRegex=fileBasenameExcludeRegex,
                    paramPathRegex=paramPathRegex,
                    indexPathRegex=indexPathRegex,
                    dryRun=dryRun,
                    monitorProgress=monitorProgress,
                    abortEvent=abortEvent,
                    mergeParams=mergeParams,
                    callback=callback,
                    minDateSec=_narrowed(minDateSec,dbMinDateSec,max) if isinstance(fileMgr,ADatabaseFileMgr) else minDateSec,
                    maxDateSec=_narrowed(maxDateSec,dbMaxDateSec,min) if isinstance(fileMgr,ADatabaseFileMgr) else maxDateSec,
                    shiftDateSecValue=shiftDateSecValue,
                    shiftDateRegex=shiftDateRegex,
                    shiftDateInverted=shiftDateInverted,
                    silent=silent,
                    paramSearchRegex=paramSearchRegex,
                )
                for fileMgr in self.getFileMgrs()
            ]
            for future in futures:
                resultList += future.result()
        
        # if mergeParams, callbacks have not been executed yet: we want to run them on mergeParams
        if mergeParams:
            resultList=self.mergeParams(resultList)            
            if callback:
                mpCbMerge=monitorProgress.child("callbacks-after-merge")
                mpCbMerge.set_total_items(len(resultList))
                cbResults=[]
                for df in resultList:
                    if df is not None:                        
                        curMpCbMerge = mpCbMerge.child(f"merged-callback {df.name}")
                        curMpCbMerge.set_total_items(1)
                        cbResults.append(self._invokeCbIfAny(df,callback,curMpCbMerge))
                resultList=cbResults
             
        return resultList

    def loadParams(self, 
                   paramNamesList: list,
                   indexNamesList: list | None=None,
                   monitorProgress: MonitorProgress | None=None,
                   abortEvent: threading.Event | None=None, 
                   callback: Callable | None=None,
                   minDateSec: float | None=None,
                   maxDateSec: float | None=None, 
                   shiftDateSec: float | str | pd.DataFrame | None=None,
                   shiftDateRegex: str | None=None,
                   shiftDateInverted: bool | None=None,
                   silent: bool=False) -> list:        
        """Load the given parameters from the files they belong to, then merge them (see mergeParams).

        :param paramNamesList: exact parameter names (not regexes); "file basename::name" restricts a name to one file
        :param indexNamesList: index parameter of each parameter (same order), if the format needs one
        :return: loaded parameters (or callback results)
        """
                
        if not minDateSec: minDateSec=self._minDateSec
        if not maxDateSec: maxDateSec=self._maxDateSec
        if not shiftDateSec: shiftDateSec=self._shiftDateSec
        if not shiftDateRegex: shiftDateRegex=self._shiftDateRegex
        if not shiftDateInverted: shiftDateInverted=self._shiftDateInverted
        
        dfList=[]
        
        monitorProgress.set_total_items(len(self.getFileMgrs())+1) # + 1 for _getClockDrift
        shiftDateSecValue=self._getClockDrift(shiftDateSec,monitorProgress.child("_getClockDrift"))
        
        for fileMgr in self.getFileMgrs():
            paramsListForThisFile=[]
            indicesForThisFile=[]
            for idx,paramName in enumerate(paramNamesList):
                m=re.match("((.*)::)?(.*)",paramName)
                fileName=m.group(2)
                paramPath=m.group(3)

                if fileName is None or fileName==fileMgr.getBaseName():
                    paramsListForThisFile+=[paramPath]
                    if indexNamesList:
                        indicesForThisFile+=[indexNamesList[idx]]

            if len(indicesForThisFile)==0:
                indicesForThisFile=None
            if len(paramsListForThisFile)>0:
                subMp = monitorProgress.child(f"[{fileMgr.getFileType()}] {fileMgr.getBaseName()}")
                dfList += fileMgr.loadParams(paramsListForThisFile,indicesForThisFile,monitorProgress=subMp,abortEvent=abortEvent,
                                                                        minDateSec=minDateSec,maxDateSec=maxDateSec, callback=callback,
                                                                        shiftDateSec=shiftDateSecValue,
                                                                        shiftDateRegex=shiftDateRegex,shiftDateInverted=shiftDateInverted,
                                                                        silent=silent)
            else:
                monitorProgress.complete_item(f"[{fileMgr.getFileType()}] {fileMgr.getBaseName()}")
                
            if abortEvent and abortEvent.is_set():
                raise Exception("Received abort event, params scanning interrupted")            

        return self.mergeParams(dfList)

