import decimal
import json
from importlib import import_module
from pathlib import Path

import ijson
import numpy as np
from pathos.multiprocessing import Pool
from tqdm import tqdm
from track_vev import TrackVEV
from utility import printIfVerbose


def loopBenchmarks(args):
    Path(args.resultsDirectory).parent.mkdir(exist_ok=True, parents=True)   
    ## We should probably pass that directly to here instead of loading now that 
    ## we don't have stages but this will become redunant anyway soon
    with open(f"{args.buildDirectoryFilePath}/symbolDict.json", "r") as fp:
        pythonisedExpressions = json.load(fp)
        
    scanResultsPath = f"{args.resultsDirectory}/ScanResults.json"
    fieldNames = pythonisedExpressions["fieldSymbols"]
    
    trackVEV = TrackVEV(
        tuple(_drange(
                args.TRangeStart, 
                args.TRangeEnd, 
                str(args.TRangeStepSize),
            
        )),
        args.initialGuesses,
        args.verbose,
        pythonisedExpressions,
        args.loopOrder,
        args.correctVEV,
    )
    
    def streamBenchmarksIn(path, firstBm, lastBm):
        with open(f"{path}/Benchmarks.json", "r") as benchmarkFile:
            for benchmark in ijson.items(benchmarkFile, "item", use_float=True):
                if firstBm <= benchmark["bmNumber"] <= lastBm:
                    yield benchmark

    def streamResultsOut(resultsGenerator, outputFilePath):
        with open(outputFilePath, "w") as fp:
            fp.write("[\n")
            newLine = ""
            for result in resultsGenerator:
                text = json.dumps(result, indent=2)
                fp.write(newLine + text)
                fp.flush()
                newLine = ",\n"
            fp.write("\n]\n")

    def doBenchmarkWrapper(benchmark):
        ## Maybe make these explicit func args instead of pulling from outside func scope
        return doBenchmark(trackVEV, args, fieldNames, args.resultsDirectory, benchmark)

    benchmarkGenerator = streamBenchmarksIn(
        args.resultsDirectory,
        args.firstBenchmark,
        args.lastBenchmark,
    )

    if args.workers > 1:
        with Pool(args.workers) as pool:
            ## consider moving to apply_async to impose timeout for extra safety
            resultsGenerator = tqdm(
                pool.imap_unordered(doBenchmarkWrapper, benchmarkGenerator, chunksize=args.chunkSize),
                total = args.numBenchmarks,
                desc = "Computing thermal history",
                unit = "bm",
                smoothing = 0.1,
            )


            streamResultsOut(
                resultsGenerator,
                scanResultsPath,
            )
    else:
        resultsGenerator = (
            doBenchmarkWrapper(benchmark)
            for benchmark in tqdm(
                benchmarkGenerator,
                total = args.numBenchmarks,
                desc = "Computing thermal history",
                unit = "bm",
            )
        )
        
        streamResultsOut(
            resultsGenerator,
            scanResultsPath,
        )

def doBenchmark(
    trackVEV, 
    args, 
    fieldNames, 
    resultsDirectory,
    benchmark,
):
    printIfVerbose(f"Starting benchmark: {benchmark['bmNumber']}", args.verbose)

    minimizationResult = trackVEV.trackVEV(benchmark)

    filename = f"{resultsDirectory}/BM_{benchmark['bmNumber']}"

    if args.bSave:
        printIfVerbose(f"Saving raw data of {benchmark['bmNumber']} to {filename}.json", args.verbose)
        with open(f"{filename}.json", "w") as fp:
            fp.write(json.dumps(minimizationResult, indent=4))
            
    if args.bPlot:
        printIfVerbose(f"Plotting {benchmark['bmNumber']}", args.verbose)

        import_module(args.plotDataModule).plotData(minimizationResult, filename, fieldNames)

    return processData(
                minimizationResult,
                benchmark["bmInput"],
                fieldNames,
                args.strengthCutOff,
            )


def processData(
    result, 
    bmInput, 
    fieldNames, 
    strengthCutOff
):
    processedResult = {
        "bmNumber": result["bmNumber"],
        "bmInput": bmInput,
        "failureReason": result["failureReason"],
        "PTData": None,
        "strong": False,
    }

    if result["failureReason"]:
        return processedResult 

    allFieldValues = result["vevLocation"] / np.sqrt(result["T"])
    allFieldValuesD = np.diff(allFieldValues)
    allFieldValuesT = allFieldValues.transpose() 
    
    fieldLengthDiff = np.array([ np.linalg.norm(allFieldValuesT[idx]) 
                       - np.linalg.norm(allFieldValuesT[idx+1]) 
                       for idx in range(len(allFieldValuesT)-1) ])  
    
    ## Symmetric index should be the last jump above 0.1 in the length list
    PTIndices = {int(len(fieldLengthDiff) -np.argmax(fieldLengthDiff[::-1] > 0.1) -1)}
    ## Get the rest of the large jumps 
    PTIndices.update(int(idx) for idx in (fieldLengthDiff >= 0.2).nonzero()[0])
    
    processedResult["steps"] = len(PTIndices)
 
    complexList = np.abs( np.array(result["vevDepthImag"]) / np.array(result["vevDepthReal"])
                  ) > 1e-8 

    if len(PTIndices) > 0:
        results = []
         
        for idx in PTIndices:
            if not processedResult["strong"]:
                processedResult["strong"] = bool(fieldLengthDiff[idx] > strengthCutOff)
            
            EFTBreak = ""
            
            if result["violatedHardScale"][idx] or result["violatedHardScale"][idx+1]:
                EFTBreak += "violatedHardScale"
            
            if complexList[idx] or complexList[idx+1]:
                if EFTBreak:
                    EFTBreak+= "&"
                EFTBreak += "complex"

            resultDic = {
                "Tc": result["T"][idx], 
                "strength": float(fieldLengthDiff[idx]),
                "EFTBreak": EFTBreak if EFTBreak else False,
            }
            
            for fieldNameIdx, fieldJumps in enumerate(allFieldValuesD):
                if abs(fieldJumps[idx]) > 0.1:
                    resultDic[fieldNames[fieldNameIdx]] = float(fieldJumps[idx])
            results.append(resultDic)
         
        processedResult["PTData"] = results
    
    return processedResult


## This (sometimes) avoids floating point error in T gotten by np.arange or linspace
## However one must be careful as 1 = decimal.Decimal(1.000000000000001)
def _drange(start, end, jump):
    start = decimal.Decimal(start)
    while start <= end:
        yield float(start)
        start += decimal.Decimal(jump)

