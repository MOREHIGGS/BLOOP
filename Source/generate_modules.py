import importlib.util
import subprocess
import sys
import time
from collections import defaultdict
from hashlib import md5
from math import pi, sqrt
from textwrap import dedent

import nlopt
from jinja2 import Environment
from utility import printIfVerbose


def generateModules(
    veffExpressions,
    verbose,
    loopOrder,
    profile,
    allSymbols, 
    scalarMatricesExpression,
    scalarMassNames,
    scalarPermutationMatrix,
    scalarRotationMatrix,
    vectorMasses,
    vectorShorthands,
    gccFlags,
    fieldNames,
    args, 
    matchingStages,
    boundedEqs,
    pertSymbols,
    betaFunctions,
    hardScaleEq,
):
    
    veffModule = generateVeffModule(
        veffExpressions, 
        allSymbols
    )

    boundedModule = generateBoundedModule(
        allSymbols,
        boundedEqs, 
    )
    
    pertModule = generatePerturbativityModule(
        allSymbols,
        pertSymbols,
    )

    betaFunctionModule = generateBetaFunctionModule(
        allSymbols, 
        betaFunctions
    )

    hardScaleModule = generateHardScaleModule(
        allSymbols, 
        hardScaleEq
    )
    computeMassesModule = generateComputeMassesModule(
        allSymbols,
        scalarMatricesExpression,
        scalarMassNames,
        scalarPermutationMatrix,
        scalarRotationMatrix,
        vectorMasses,
        vectorShorthands,
        loopOrder,
    )
    
    matchModule = generateMatchModule(
        allSymbols,
        matchingStages,
    )
    
    matchModule = generateHardScaleModule(
        allSymbols,
        hardScaleEq,
    )
    
    evaluatePotentialModule = generateEvaluatePotentialModule(
        loopOrder,
        allSymbols, 
        fieldNames,
        veffModule,
        computeMassesModule,
        matchModule,
        boundedModule,
        pertModule,
        betaFunctionModule,
        hardScaleModule,
        args.absLocalTolerance,
        args.absGlobalTolerance,
        args.relLocalTolerance,
        args.relGlobalTolerance,
        args.bgfLowerBounds,
        args.bgfUpperBounds,
    )
    
    setupModule = generateSetupFile(
        loopOrder, 
        gccFlags,
        profile,
    )
    
    def getHash(filePath):
        try:
            with open(filePath, "r") as f:
                return md5(f.read().encode()).hexdigest()
        except FileNotFoundError:
            return None

    cythonModulesDir = args.buildDirectoryFilePath
    
    if (md5(evaluatePotentialModule.encode()).hexdigest() == getHash(f"{cythonModulesDir}/TrackVEVModules{loopOrder}.pyx") and
        md5(setupModule.encode()).hexdigest() == getHash(f"{cythonModulesDir}/Setup{loopOrder}.py") and
        importlib.util.find_spec(f"TrackVEVModules{loopOrder}") is not None):
        
        printIfVerbose("Using previously compiled code", verbose)
        return 0
    
    with open(f"{cythonModulesDir}/TrackVEVModules{loopOrder}.pyx", "w") as fp:
        fp.write(evaluatePotentialModule)
    
    with open(f"{cythonModulesDir}/Setup{loopOrder}.py", "w") as fp:
        fp.write(setupModule)
    
    printIfVerbose("Compiling cython modules", verbose)
    
    ti = time.time()
    compliation = subprocess.run(
        [sys.executable, f"Setup{loopOrder}.py", "build_ext", "--inplace"],
        cwd=cythonModulesDir,
        capture_output=True,
        check=False,
        text=True,
    )

    if compliation.returncode:
        print(compliation.stderr)
        return -1

    printIfVerbose(f'Compilation took {time.time() - ti} seconds.', verbose)

    return 0

def generateSetupFile(
    loopOrder, 
    gccFlags,
    profile,
):
    gccFlags = [f"-{flag}" for flag in gccFlags]
    return Environment().from_string(dedent("""\
        #!/usr/bin/env python3
        # -*- coding: utf-8 -*-
        from setuptools import setup, Extension
        from Cython.Build import cythonize
        extensions = [Extension(
           "TrackVEVModules{{loopOrder}}", 
            ["TrackVEVModules{{loopOrder}}.pyx"], 
            extra_compile_args = {{gccFlags}},
        )]
        
        setup(
            name="TrackVEVModules{{loopOrder}}",
            ext_modules = cythonize(
                    extensions, 
                    compiler_directives={
                        "language_level": "3", 
                        "boundscheck": False,
                        "nonecheck":False,
                        "wraparound": False,
                        "cdivision": True,
                        "profile": {{profile}},
                        },
            ),
        )
    """)).render(**locals())
    
def generateBoundedModule(allSymbols, boundedEqs):
    return Environment().from_string(dedent("""\
        cdef bool checkBoundedEqs(double *params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
        {%- endfor %}
        
        {%- for expr in boundedEqs %}
            if not ({{expr}}):
                return False
        {%- endfor %}
            return True 
    """)).render(**locals())

def generatePerturbativityModule(allSymbols, pertSymbols):
    return Environment().from_string(dedent("""\
        cdef bool checkPerturbativity(double *params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
        {%- endfor %}
        
        {%- for sym in pertSymbols %}
            if {{sym}} > 4*{{pi}}:
                return False
        {%- endfor %}
            return True 
    """)).render(**locals(), pi=pi)

def generateMatchModule(allSymbols, matchingStages):
    ## Consider removing unnecessary buffering for temporal scalars and 
    ## only unpack/pack needed symbols,
    ## at time of writing makes no (measurable) difference to performance
    return Environment().from_string(dedent("""\
        cdef void match(double *params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
            cdef double {{ symbol }}Buf 
        {%- endfor %}
        
        {%- for matchingEqs in matchingStages %}
        
        {#  Only the matching equations need buffering, not RGEs
            So we exploit that we match, then apply RGEs to split
            based on index being odd/even the need to buffer #}    
        {%- if loop.index0 % 2 == 0 %}
        
        {%- for eq in matchingEqs %}
            {{eq.identifier}}Buf = {{eq.expression}}
        {%- endfor %}
        
        {%- for eq in matchingEqs %}
            {{eq.identifier}} = {{eq.identifier}}Buf 
        {%- endfor %}
        
        {%- else %}
        {%- for eq in matchingEqs %}
            {{eq.identifier}} = {{eq.expression}}
        {%- endfor %}
        
        {%- endif %}
        {%- endfor %}
        
        {%- for symbol in allSymbols %}
            params[{{ loop.index0 }}] = {{ symbol }}
        {%- endfor %}
    """)).render(**locals())

def generateEvaluatePotentialModule(
    loopOrder, 
    allSymbols, 
    fieldNames, 
    veffSubModules, 
    computeMassesModule,
    matchModule,
    boundedModule,
    pertModule,
    betaFunctionModule,
    hardScaleModule,
    absLocalTol,
    absGlobalTol,
    relLocalTol,
    relGlobalTol,
    lowerBounds,
    upperBounds,
):
    globalAlgorithm = nlopt.GN_DIRECT_NOSCAL
    localAlgorithm = nlopt.LN_BOBYQA
    numberOfFields = len(fieldNames) 

    return Environment().from_string(dedent("""\
        from libc.complex cimport csqrt, clog
        from libc.math cimport log, sqrt
        cimport cython

        from nlopt cimport *
        cdef extern: 
            void* nlopt_create(int, unsigned)
            void nlopt_destroy(void*)
            int nlopt_set_min_objective(void*, void*, void*)
            int nlopt_optimize(void*, void*, void*)
            int nlopt_set_lower_bounds(void*, void*)
            int nlopt_set_upper_bounds(void*, void*)
            int nlopt_set_xtol_abs1(void*, double)
            int nlopt_set_xtol_rel(void*, double)

        cpdef findGlobalMinimum(
            double [:, ::1] initialGuesses,
            double [::1] parameters,
        ):
            cdef double deepest
            cdef double depth
            cdef int i
            cdef double [:] vevLocation = initialGuesses[0].copy()
            
            cdef list nloptErrors = [
                "NLOPT_FAILURE",
                "NLOPT_INVALID_ARGS",
                "NLOPT_OUT_OF_MEMORY",
                "NLOPT_ROUNDOFF_LIMITED",
                "NLOPT_FORCED_STOP",
            ]
            
            cdef double upperBounds[{{ numberOfFields }}] 
        {% for bound in upperBounds %}
            upperBounds[{{ loop.index0 }}] = {{ bound }}
        {%- endfor %}

            cdef double lowerBounds[{{ numberOfFields }}] 
        {% for bound in lowerBounds %}
            lowerBounds[{{ loop.index0 }}] = {{ bound }}
        {%- endfor %}
            
            if not checkBoundedEqs(&parameters[0]):
                return "Failed a bounded from below condition."

            if not checkPerturbativity(&parameters[0]):
                return "A coupling is larger than 4pi."
            
            match(&parameters[0])
    
            cdef void* optGlobal = nlopt_create({{ globalAlgorithm }}, {{ numberOfFields }})
            nlopt_set_min_objective(optGlobal, <void*>&evaluatePotential_NLopt, <void*>&parameters[0])
            nlopt_set_lower_bounds(optGlobal, &lowerBounds[0])
            nlopt_set_upper_bounds(optGlobal, &upperBounds[0])
            nlopt_set_xtol_abs1(optGlobal, {{ absGlobalTol }})
            nlopt_set_xtol_rel(optGlobal, {{ relGlobalTol}})

            cdef void* optLocal = nlopt_create({{ localAlgorithm }}, {{ numberOfFields }})
            nlopt_set_min_objective(optLocal, <void*>&evaluatePotential_NLopt, <void*>&parameters[0])
            nlopt_set_lower_bounds(optLocal, &lowerBounds[0])
            nlopt_set_upper_bounds(optLocal, &upperBounds[0])
            nlopt_set_xtol_abs1(optLocal, {{ absLocalTol }})
            nlopt_set_xtol_rel(optLocal, {{ relLocalTol}})

            
            cdef int resultCode
            resultCode = nlopt_optimize(optGlobal, <void*>&vevLocation[0], &deepest)
            nlopt_destroy(optGlobal)
            
            if resultCode < 0:
                return nloptErrors[-resultCode - 1]
            
            resultCode = nlopt_optimize(optLocal, <void*>&vevLocation[0], &deepest)

            if resultCode < 0:
                return nloptErrors[-resultCode - 1]
                
            for i in range(1, initialGuesses.shape[0]):
                resultCode = nlopt_optimize(optLocal, <void*>&initialGuesses[i,0], &depth)
                
                if resultCode < 0:
                    return nloptErrors[-resultCode - 1]
                
                if depth < deepest:
                    vevLocation = initialGuesses[i] 
                    deepest = depth

            nlopt_destroy(optLocal)
            return list(vevLocation), evaluatePotential_C(&vevLocation[0], &parameters[0])

        cdef double evaluatePotential_NLopt(unsigned int n, double *fields, double *grad, void *parameters) noexcept:
            return evaluatePotential_C(&fields[0], <double*>parameters).real

        cpdef complex evaluatePotential_Python(double[::1] fields, double[::1] parameters):
                return evaluatePotential_C(&fields[0], &parameters[0])

        cdef complex evaluatePotential_C(double *fields, double *parameters):
        {% for name in fieldNames %}
                parameters[{{ allSymbols.index(name) }}] = fields[{{ loop.index0 }}]
        {%- endfor %}
                computeMasses(parameters)
                return veff(parameters)

        {{computeMassesModule}}

        {{ veffSubModules }}

        {{ matchModule }}
        
        {{ boundedModule }}

        {{ pertModule }}
        
        {{ betaFunctionModule }}
    
        {{ hardScaleModule }}
    """)).render(**locals())

def generateBetaFunctionModule(allSymbols, betaFunctions):
    betaFunctionSymbols = {eq["identifier"] for eq in betaFunctions}
    return Environment().from_string(dedent("""\
        cpdef object betaFunction(double RGScale, double [::1] params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
            cdef double {{symbol}}Buf 
        {%- endfor %}
        
        {%- for eq in betaFunctions %}
            {{eq.identifier}}Buf = {{eq.expression}}
        {%- endfor %}
            
            cdef double RGScaleInv = 1.0/RGScale
            cdef double paramsBuf[{{allSymbols|length}}]
        
        {%- for symbol in allSymbols %}
        {%- if symbol in betaFunctionSymbols %}
            paramsBuf[{{ loop.index0 }}] = RGScaleInv* {{symbol}}Buf
        {%- else %}
            paramsBuf[{{ loop.index0 }}] = 0 
        {%- endif %}
        {%- endfor %}
            return paramsBuf 
    """)).render(**locals())


def generateVeffModule(veffExpressions, allSymbols):
    ## NOTE this is the one thing the can return complex
    veffExprs, subExprAssignment = commonSubExprElimination(veffExpressions)

    return Environment().from_string(dedent("""\
        cdef double complex veff(double *params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
        {%- endfor %}
        {%- for expr in subExprAssignment %}
            {{expr}}
        {%- endfor %}
            cdef double complex v = 0.0
        {%- for expr in veffExprs %}
            v+= {{expr}}
        {%- endfor %}
            return  v
    """)).render(**locals())


def generateHardScaleModule(allSymbols, hardScaleEq):
    return Environment().from_string(dedent("""\
        cpdef double hardScale(double [::1] params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
        {%- endfor %}
        
            return {{ hardScaleEq }}
    """)).render(**locals())

def commonSubExprElimination(veffExpressions):
    def findSubExpr(string, sub, start):
        indices = []
        while True:
            index = string.find(sub, start)
            if index == -1:
                break
            indices.append(index)
            start = index + 1
        return indices
    ## sqrt and logs are expensive so compute them once and reuse them
    ## in theory the compiler should do this already but given how large NNLO is
    ## I believe the compiler is skipping some optimisations
    ## Currently this has no measurable impact on perfomance. 
    ## Probably because we are memory bound
    functions = ["csqrt","clog"]
    subExprAssignment = []
    
    for function in functions:
        subExprDict = defaultdict(int)
        for expr in veffExpressions:
            subExprIndices = findSubExpr(expr, function, 0)
            for idx in subExprIndices:
                ## Find all ) after the sub expression
                closeIndices = findSubExpr(expr, ")", idx)
                ## Find a sub string where #( = #) so that we have a whole sub expression
                ## This ensures we capture properly something like log(T/sqrt(x) + (x*x*x)) 
                for idxclose in closeIndices:
                    if expr[idx: idxclose+1].count("(") == expr[idx: idxclose+1].count(")"):
                        break
                    
                subExprDict[expr[idx : idxclose+1]] += 1
        
        for idx, (subExpr, exprCount) in enumerate(subExprDict.items()):
            if exprCount > 2:
                subExprAssignment.append(f"cdef double complex {function}{idx} = {subExpr}")
                for idx2, expr in enumerate(veffExpressions):
                    veffExpressions[idx2]= expr.replace(subExpr, f"{function}{idx}")
    
    return veffExpressions, subExprAssignment

def generateComputeMassesModule(
    allSymbols, 
    scalarMatricesExpressions,
    scalarMassNames,
    scalarPermutationMatrix,
    scalarRotationMatrix,
    vectorMasses,
    vectorShorthands,
    loopOrder,
):
    ## Proving this works is left as an excerise for the reader :)    
    scalarMassMatrixSizes = [int(-0.5 +sqrt(1+8*len(expressions))/2) for expressions in scalarMatricesExpressions ]
    ## TODO move this to helper
    eigenvalueAssignment = []
    
    for idxSym, symbol in enumerate(scalarMassNames):
        idxShift = 0
        for idxSize, n in enumerate(scalarMassMatrixSizes):
            if idxSym < n + idxShift:
                eigenvalueAssignment.append((symbol, idxSym - idxShift, idxSize))
                break
            idxShift += n

    bEigenVectors = 0 if loopOrder ==1 else 1

    return Environment().from_string(dedent("""\
        ## DEV note: netlib.org hosts documention for lapack/blas
        ## DEV note: REMINDER THAT FORTRAN IS TRANPOSE RELATIVE TO C
        from scipy.linalg.cython_lapack cimport dsyevd
        from scipy.linalg.cython_blas cimport dgemm

        cdef void computeMasses(double *params):
        {%- for symbol in allSymbols %}
            cdef double {{ symbol }} = params[{{ loop.index0 }}]
        {%- endfor %}
            cdef int info
        {%- for scalarMatrixExpressions in scalarMatricesExpressions %}
            {%- set i = loop.index0 %}
            {%- set n = scalarMassMatrixSizes[loop.index0] %}
            cdef double scalarMM{{i}}[{{n}}][{{n}}]
            cdef double eigenvalues{{ i }}[{{ n }}]
            cdef int n{{ i }} = {{ n }}
            cdef int lda{{ i }} =  {{ n }} 
            cdef int lwork{{ i }} = {{1 + 6*n +2*n*n if bEigenVectors else 2*n+1}}
            cdef int liwork{{ i }} = {{3+5*n if bEigenVectors else 1}} 
            cdef double work{{ i }}[{{1 + 6*n +2*n*n if bEigenVectors else 2*n+1}}]
            cdef int iwork{{ i }}[{{3+5*n if bEigenVectors else 1}}] 
            ## TODO(?) check for NaN and inf 
            {% for expression in scalarMatrixExpressions %}
            scalarMM{{i}}{{expression.identifier}}= {{expression.expression}}
            {% endfor %}
            dsyevd({{"'V'" if bEigenVectors else "'N'"}}, 
                    'L', &n{{ i }},
                   &scalarMM{{ i }}[0][0], &lda{{ i }},
                   &eigenvalues{{ i }}[0],
                   &work{{ i }}[0], &lwork{{ i }},
                   &iwork{{ i }}[0], &liwork{{ i }},
                   &info)
            
            if info:
                if info < 0: 
                    raise ValueError(f"Argument {-info} to dsyevd had an illegal value for scalarMassMatrix{{i}}")
                else:
                    raise RuntimeError(f"dsyevd failed to converge for scalarMassMatrix{{i}} (info={info})")
        {%- endfor %}
        {%- if bEigenVectors %}
            cdef int i = 0
            cdef int j = 0

            {% set n = scalarMassMatrixSizes|sum %}
            cdef double eigenvectors[{{n}}][{{n}}]
            for i in range({{n}}):
                for j in range({{n}}):
                    {% set offset = namespace(value=0) %}
                    {% for size in scalarMassMatrixSizes %}
                    {% if loop.first %}if{% else %}elif{% endif %} 0<=i-{{offset.value}} < {{size}} and 0<=j-{{offset.value}} < {{size}}:
                        eigenvectors[i][j] = scalarMM{{loop.index0}}[i-{{offset.value}}][j-{{offset.value}}]
                    {% set offset.value = offset.value + size %}
                    {% endfor %}
                    else:
                        eigenvectors[i][j] = 0
        {%- if not scalarPermutationMatrix == none %}
            {% set n = scalarMassMatrixSizes|sum %}
            cdef double scalarPermutationMatrix[{{n}}][{{n}}]
            {% for expression in scalarPermutationMatrix %}
            scalarPermutationMatrix{{expression.identifier}}= {{expression.expression}}
            {%- endfor %}
            cdef double permutatedEV[{{n}}][{{n}}]
            cdef int n = {{n}}
            cdef double alpha = 1.0
            cdef double beta = 0.0 
            dgemm('N', 'N', 
                  &n, &n, &n, &alpha,  
                  &scalarPermutationMatrix[0][0], &n,
                  &eigenvectors[0][0], &n,
                  &beta, &permutatedEV[0][0], &n)
        {%- endif %}

        ##Tranpose taken symbolically here for zero overhead handling of fortran - c memory maps
        {%- for thing in scalarRotationMatrix %}
        {%- if thing.expression != '0.' %}
            params[{{allSymbols.index( thing.expression )}}] = permutatedEV{{thing.identifier}}
        {%- endif %}
        {%- endfor %}

        {%- endif %}
        {%- for symbol, localIdx, blockIdx in eigenvalueAssignment %}
            params[{{allSymbols.index( symbol )}}] = eigenvalues{{ blockIdx }}[{{localIdx }}]
        {%- endfor %}

        {%- for expression in vectorMasses %}
            params[{{allSymbols.index(expression.identifier)}}] = {{ expression.expression }}
        {%- endfor %}

        {%- for expression in vectorShorthands %}
            params[{{allSymbols.index(expression.identifier)}}] = {{ expression.expression }}
        {%- endfor %}
    """)).render(**locals())

