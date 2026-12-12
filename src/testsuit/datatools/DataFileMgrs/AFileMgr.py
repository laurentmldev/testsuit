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

"""Base class of all data file readers ("file managers"), and the pretty_str() description of a parameter.

A file manager lists the parameters (fields) of one data file and loads the requested ones as pandas objects
indexed by dates in seconds since epoch. Concrete classes implement getFieldNames() and loadParams();
findParams() and finalizeParam() apply the common logic (regex selection, clock correction, time range, naming).

Importing this module changes nothing in pandas. Applications (CLI commands, mexploit runs)
call enable_pandas_display_helpers() to get 6-decimal float display and the df.pstr() shortcut.
"""
from __future__ import annotations

import os,abc,re

import pandas as pd
import inspect
import threading
from typing import Any
from collections.abc import Callable
from testsuit.misc.MonitorProgress import MonitorProgress

from testsuit.datatools.datatoolbox import getDfName

def _float6(x: float) -> str:
    return '%.6f' % x

def pretty_str(data: pd.DataFrame | pd.Series) -> str:
    """Detailed description of a parameter for exploitation logs: values, duration, time range, NaN count,
    average sample rate, origin and, for numeric data, mean/min/max with their dates.
    Also available as df.pstr() once enable_pandas_display_helpers() has been called."""
    with pd.option_context('display.float_format', _float6):
        return _pretty_str(data)

def _pretty_str(self: pd.DataFrame | pd.Series) -> str:

    nbNan=0
    if isinstance(self, pd.DataFrame):
        nbNan = self.isna().sum().sum()
    else:
        nbNan = self.isna().sum()
        
    durationSec=self.index[-1]-self.index[0]
    contentsStr=None
    if self.index.dtype == 'float64':
        df_copy = self.copy(deep=False)
        df_copy.index = pd.to_datetime(df_copy.index, unit='s')
        contentsStr=df_copy.__repr__()    
    else: contentsStr=self.__repr__()
    
    def _fmt_ts(ts: object) -> str:
        if self.index.dtype == 'float64':
            return pd.to_datetime(ts, unit='s').strftime('%Y-%m-%d %H:%M:%S.%f')
        return str(ts)
        
    finalStr="\n-----------------------------------------"
    
    finalStr+=f"\n{contentsStr}"
    finalStr+=f"\nDuration: {durationSec:0.6f}s"
    finalStr+=f"\nTime Range: [ {self.index[0]:0.6f}s , {self.index[-1]:0.6f}s ]"
    if nbNan>0:
        finalStr+=f"\nNb NaN: {nbNan}"
    if durationSec>0:
        avgSampleRate=len(self)/(self.index[-1]-self.index[0])
        finalStr+=f"\nAvg Sample Rate: {avgSampleRate:0.2f} Hz"
    if hasattr(self,"origin"):
        finalStr+=f"\nOrigin: {self.origin}"
    if len(self)>1 and nbNan!=len(self): # no mean to compute min/max/mean for a single value
        dtype_to_check = self.iloc[:, 0].dtype if isinstance(self, pd.DataFrame) else self.dtype
        if pd.api.types.is_numeric_dtype(dtype_to_check):
            minVal = self.min()
            maxVal = self.max()
            meanVal = self.mean()
            idxMin = self.idxmin()
            idxMax = self.idxmax()
            
            # Flatten Series to scalars (handles single-column DataFrames)
            if isinstance(minVal, pd.Series):
                minVal = minVal.iloc[0]
                maxVal = maxVal.iloc[0]
                meanVal = meanVal.iloc[0]
                idxMin = idxMin.iloc[0]
                idxMax = idxMax.iloc[0]            
                
            finalStr+=f"\nmean= {meanVal:.6f}"
            finalStr+=f"\nmin= {minVal:.6f} @ {_fmt_ts(idxMin)}"
            finalStr+=f"\nmax= {maxVal:.6f} @ {_fmt_ts(idxMax)}"
            
    
    finalStr+="\n-----------------------------------------\n"
    return finalStr

def enable_pandas_display_helpers() -> None:
    """Process-wide pandas settings for testsuit applications: floats displayed with 6 decimals, and
    DataFrame/Series.pstr() as a shortcut for pretty_str(). Libraries importing testsuit need not call it."""
    pd.set_option('display.float_format', _float6)
    pd.DataFrame.pstr = pretty_str
    pd.Series.pstr = pretty_str

from testsuit.misc.logger import get_logger

from testsuit.datatools import datatoolbox

class AFileMgr(metaclass=abc.ABCMeta):
    """Common API of the data file readers (one subclass per file format)."""

    def __init__(self,filename: str,fileIdx: int,continueOnError: bool=False) -> None:
        """
        :param filename: path of the data file
        :param fileIdx: position of this file in the caller's file list (see getFileIdx())
        :param continueOnError: on a per-parameter error, log it and skip the parameter instead of raising
        """
        self.__filename=filename
        self._nbEntries=None
        self._fieldNamesList=None
        self.__fileIdx=fileIdx
        self._continueOnError=continueOnError
    
    def getNbEntries(self) -> int | None:
        """Size of data"""      
        return self._nbEntries

    def getFileName(self) -> str:
        """Full file name"""
        return self.__filename
    
    def getBaseName(self) -> str:
        """File basename"""
        return os.path.basename(self.__filename)
    
    def getFileInfo(self) -> list:
        """Some metadata as array of string"""
        return ["File: "+self.getBaseName()]
    
    def getFileIdx(self) -> int:
        """Position of the file in the caller's file list (0 when there is no list)"""
        return self.__fileIdx
    
    def getFileType(self) -> str:
        """Some name of the file type (ex: CSV, H5, ...)"""
        return "???"
    
    def setContinueOnError(self,continueOnError: bool) -> None:
        """In some cases, tell if processing shall continue as far as possible"""
        self._continueOnError=continueOnError
        
    def getFieldNames(self) -> list:
        """Return list of all fields contained in this file, so that user can pick ones he want."""
        return self._fieldNamesList
    
    def prepareFile(self,progressCb: MonitorProgress) -> str | None:
        """Do some preliminary processing, for ex cleaning CSV file header"""
        raise Exception("unimplemented method 'prepareFile' for file '"+self.getFileName()+"'")

    # if dryRun: return dummy result, just to fake real process but faster
    def findParams(self, paramPathRegex: str | None,indexPathRegex: str | None=None,
                   dryRun: bool=False,
                   monitorProgress: MonitorProgress | None=None,
                   abortEvent: threading.Event | None=None,
                   excludeParamsRegex: list | tuple | str | None=("/timestamp",),
                   minDateSec: float | None=None,
                   maxDateSec: float | None=None, 
                   shiftDateSec: float | str | pd.DataFrame | None=None,
                   shiftDateRegex: str | None=None,
                   shiftDateInverted: bool | None=None,
                   silent: bool=False,
                   callback: Callable | None=None) -> list:
        
        """Load the parameters of this file matching paramPathRegex.

        :param paramPathRegex: regex (or partial path) of the parameters to load, optionally prefixed by
            "fileRegex::" (see datatoolbox.getFileParamMatchRegex). None matches every parameter.
        :param indexPathRegex: regex of the parameters to use as index, one per matching parameter
        :param dryRun: return the matching parameters with empty contents (no data extraction)
        :param monitorProgress: progress tracker (required)
        :param abortEvent: set by the caller to interrupt loading
        :param excludeParamsRegex: regex, or list of regexes, of parameters to skip
        :param minDateSec: minimal date in seconds since epoch 1970-01-01
        :param maxDateSec: maximal date in seconds since epoch 1970-01-01
        :param shiftDateSec: constant date offset in seconds, or clock drift parameter (already loaded as a DataFrame
            by FolderParamMgr). A drift is interpolated on the parameter's dates; values outside the overlapping
            range are discarded.
        :param shiftDateRegex: "fileRegex::paramRegex" selecting the parameters to which shiftDateSec applies
        :param shiftDateInverted: the drift parameter is indexed by reference dates and holds the opposite correction
        :param silent: fewer log messages
        :param callback: called on each loaded parameter instead of returning it (see _invokeCbIfAny)
        :return: matching parameters (empty list if none), or the callback results
        """
    
        paramNamesList=[]
        indexNamesList=[]

        # compile param and index path as a regex
        regexParam=None
        regexParamExclude=[]
        regexIndex=None

        if paramPathRegex is not None:            
            try:
               regexParam=datatoolbox.getFileParamMatchRegex(paramPathRegex)
            except Exception as e:
                    raise Exception("unable to compile paramPathRegex regular exception '"+str(paramPathRegex)+"' : "+str(e))                
        
        if excludeParamsRegex is not None:
            if isinstance(excludeParamsRegex,str):
                excludeParamsRegex=[excludeParamsRegex]
            try:
                for regex in excludeParamsRegex:
                    regexParamExclude.append(datatoolbox.getFileParamMatchRegex(regex))
            except Exception as e:
                    raise Exception("unable to compile excludeParamsRegex regular exception '"+str(excludeParamsRegex)+"' : "+str(e))                
            
        if indexPathRegex is not None:
            try:
                regexIndex=datatoolbox.getFileParamMatchRegex(indexPathRegex)            
            except Exception as e:
                raise Exception("unable to compile indexPathRegex regular exception '"+str(indexPathRegex)+"' : "+str(e))
        
        # find all matching parameters and indices
        for fieldName in self.getFieldNames():
            paramIsMatching=False
            if (regexParam is None or regexParam.match(fieldName)):
                paramIsMatching=True
                for regex in regexParamExclude:
                    if regex.match(fieldName):
                        paramIsMatching=False
                        
                if paramIsMatching:
                    paramNamesList.append(fieldName)
                    
            if indexPathRegex is not None and regexIndex.match(fieldName):
                indexNamesList.append(fieldName)

        if len(paramNamesList)==0:
            monitorProgress.set_total_items(1)
            monitorProgress.complete_n(1)
            return []
        
        
        if indexPathRegex is not None and len(indexNamesList)!=len(paramNamesList):
            raise Exception("["+self.getBaseName()+"] "+str(len(paramNamesList))+" param(s) matching for expression '"
                            +paramPathRegex+"', while "+str(len(indexNamesList))+" param(s) matching for explicit indices '"+indexPathRegex+"'")
            
        if dryRun:
            monitorProgress.set_total_items(len(paramNamesList))
            dataframes=[]            
            for param in paramNamesList:
                df=pd.DataFrame({ param: []}, index = [])                
                df.name=param
                df.origin=self.getFileName()                
                dataframes.append(self._invokeCbIfAny(df,callback,monitorProgress))                 
            return dataframes

        rst = self.loadParams(paramNamesList,indexNamesList,monitorProgress=monitorProgress,abortEvent=abortEvent,
                                    minDateSec=minDateSec,maxDateSec=maxDateSec,
                                    shiftDateSec=shiftDateSec,shiftDateRegex=shiftDateRegex,shiftDateInverted=shiftDateInverted,
                                    silent=silent,callback=callback
                                    )

        if not callback:
            for df in rst:
                if df is not None:
                    df.match=paramPathRegex
        
        return rst
        
    def dumpParamsTxt(self,key: str | None=None,item: Any=None,depth: int=0,path: str="") -> str:
        """Parameter names of this file, one per line (tab-indented). The arguments are only used by H5FileMgr's recursive version.
        TODO: only used by datatoolbox:loadDataframeFromFile, to be removed (applicative code)"""
        strTxt=""
        for fieldname in self.getFieldNames():
            strTxt+="\t"+fieldname+"\n"

        return strTxt
    

    def _invokeCbIfAny(self,df: pd.DataFrame,callback: Callable | None,monitorProgress: MonitorProgress) -> Any:
        """Return callback(df) if a callback is provided, else df, and complete one step of monitorProgress.

        A callback declaring a 'monitorProgress' parameter receives a child monitor (which completes the step)
        instead. monitorProgress.set_total_items() must have been called before: dryRun and real loading
        count their steps differently."""
        if callback:     
            if 'monitorProgress' in inspect.signature(callback).parameters:                    
                return callback(df,monitorProgress=monitorProgress.child(f"callback {df.name}", renameIfExist=True))
            rst=callback(df)                
            monitorProgress.complete_n(1)
            return rst   

        monitorProgress.complete_n(1)
        return df
            
    def finalizeParam(self,dfParam: pd.DataFrame | pd.Series | None,name: str,indexName: str,origin: str,
                  columns: list | None=None, callback: Callable | None=None,
                  minDateSec: float | None=None,maxDateSec: float | None=None,
                  shiftDateSec: float | str | pd.DataFrame | None=None,shiftDateRegex: str | None=None,shiftDateInverted: bool | None=None,silent: bool=False,
                  monitorProgress: MonitorProgress | None=None) -> Any:
        """Common post-processing of a loaded parameter: clock correction, then min/max date, then naming
        ('tmp_xxx/' path components are removed from names), then callback.

        See findParams for the other arguments.

        :param dfParam: loaded values (None is returned as is)
        :param name: parameter name, set as dfParam.name
        :param indexName: index name, set as dfParam.index.name
        :param origin: unused, dfParam.origin is always this file's name
        :param columns: names to give to the DataFrame columns
        :param shiftDateSec: constant offset, or drift DataFrame (a parameter name has already been loaded by FolderParamMgr)
        :return: the processed parameter (or the callback result), None if clock correction failed with continueOnError
        """
             
        monitorProgress.set_total_items(1)
        
        if dfParam is None: 
            return None
        
        # apply date shift (check corresponding file/param name regex if any provided)
        if shiftDateSec is not None:
            isShiftDateActive=True        
            if shiftDateRegex:
                isShiftDateActive=False
                m=re.match("((.*)::)?(.*)?",shiftDateRegex)
                fileBasenameRegex=m.group(2)
                paramPathRegex=m.group(3)
            
                if fileBasenameRegex is None or re.search(fileBasenameRegex,self.getBaseName()):
                    if paramPathRegex is None or re.search(paramPathRegex,name):
                        isShiftDateActive=True
                        
            if isShiftDateActive:
                
                # if it's a DataFrame, than apply time drift to each index value (interpolating)
                # The DataFrame containing date correction has been previously loaded by FolderParamMgr typically.
                if isinstance(shiftDateSec,pd.Series):     # a drift parameter given as a Series: the same
                    shiftDateSec=shiftDateSec.to_frame()
                if isinstance(shiftDateSec,pd.DataFrame):
                    # the drift interpolated on the dates of the parameter (datatoolbox.applyClockDrift), within the
                    # dates both have; the drift has typically been loaded by FolderParamMgr
                    corrected=datatoolbox.applyClockDrift(dfParam,shiftDateSec,bool(shiftDateInverted))
                    if corrected is None:
                        if 'timestamp' in name.lower():
                            get_logger().info(f"[skipped clock correction of param {name} (it is itself a timestamp)]")
                            return dfParam
                        msg=f"clock data is not overlapping dates of param {name}, unable to apply clock correction"
                        if self._continueOnError:
                            monitorProgress.msg(msg=msg,msgSeverity="error")
                            return None
                        raise Exception(msg)
                    dfParam=corrected
                    dfParam.attrs["clock corrected"]=getDfName(shiftDateSec)+f" avg={shiftDateSec.mean().iloc[0]:.6f}"

                # else, constant add to each index value
                else:
                    not silent and get_logger().info(f"[applying clock offset (constant) correction to '{name}' ({shiftDateSec}s)]")
                    if shiftDateInverted==True: shiftDateSec=-shiftDateSec
                    dfParam=dfParam.copy()      # the loader's frame is not changed in place
                    dfParam.index=dfParam.index+shiftDateSec
                    dfParam.attrs["clock corrected"]=f"{shiftDateSec}"

        # apply min/max date if requested
        if minDateSec is not None or maxDateSec is not None:
            minDateSecStr = str(minDateSec) if minDateSec is not None else "-"
            maxDateSecStr = str(maxDateSec) if maxDateSec is not None else "-"
            orginalNbSamples=len(dfParam)
            dfParam=dfParam[minDateSec:maxDateSec]
            durationStr=""
            if minDateSec is not None and maxDateSec is not None:
                durationStr=f" (segment of {(maxDateSec - minDateSec)}s)"
            if len(dfParam)==0:
                get_logger().warning(f"no value for '{name}' within requested time range: [{minDateSecStr},{maxDateSecStr}]{durationStr} ")
            else:
                not silent and get_logger().info(f"[applied timeframe reduction to '{name}': [{minDateSecStr},{maxDateSecStr}]{durationStr} : {orginalNbSamples} samples -> {len(dfParam)} samples]")

        dfParam.name=re.sub(r"\/?tmp_[^/]+\/","/",name)
        dfParam.index.name=re.sub(r"\/?tmp_[^/]+\/","/",indexName)
        dfParam.origin=self.getFileName()
        if isinstance(dfParam,pd.DataFrame):
            if columns is not None:
                dfParam.columns=columns
            dfParam.columns = dfParam.columns.str.replace(r"\/?tmp_[^/]+\/", '/', regex=True)
        
        return self._invokeCbIfAny(dfParam,callback,monitorProgress)  
        
        
    @abc.abstractmethod
    def loadParams(self, paramNamesList: list,
                   indexNamesList: list | None=None,monitorProgress: MonitorProgress | None=None,
                   abortEvent: threading.Event | None=None,
                   minDateSec: float | None=None,
                   maxDateSec: float | None=None, 
                   callback: Callable | None=None,
                   shiftDateSec: float | str | pd.DataFrame | None=None,
                   shiftDateRegex: str | None=None,
                   shiftDateInverted: bool | None=None,
                   silent: bool=False) -> list:
        """Load the given parameters (exact names, not regexes). See findParams for the other arguments.

        :param paramNamesList: full names of the parameters to load
        :param indexNamesList: full name of the index parameter of each parameter, for formats where the time
            index is a separate field
        :return: loaded parameters (or callback results), each passed through finalizeParam()
        """
        ...      

    # ── aggregated reads (the Live mode of the Plot page) ─────────────────────────────────────────────────

    def loadAggregated(self, paramName: str, minDateSec: float | None, maxDateSec: float | None, bucketSec: float,
                       abortEvent: threading.Event | None = None) -> pd.DataFrame | None:
        """The parameter within [minDateSec, maxDateSec] (None: open), as the min and the max of each time bucket of
        bucketSec seconds, at their own times (testsuit.datatools.minmax): a one-column DataFrame indexed by
        seconds, None when there is no data. Here: loaded whole, then aggregated in pandas; the database loaders
        aggregate in their query instead."""
        from testsuit.datatools.minmax import minmax_buckets
        from testsuit.misc.MonitorProgress import consoleSilentProgressCb
        frames = self.loadParams([paramName], monitorProgress=MonitorProgress(name="aggregate", progressCb=consoleSilentProgressCb),
                                 abortEvent=abortEvent, minDateSec=minDateSec, maxDateSec=maxDateSec, silent=True)
        frames = [f for f in frames if isinstance(f, (pd.DataFrame, pd.Series)) and len(f)]
        if not frames:
            return None
        return minmax_buckets(frames[0], bucketSec)

    def getLastTimeSec(self, paramName: str) -> float | None:
        """The time (seconds since 1970) of the newest value of the parameter, None when it has none or when the
        format cannot tell without reading it all (the database loaders ask their server)."""
        return None
