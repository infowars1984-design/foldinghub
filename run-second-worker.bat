@echo off
set "FH=%LOCALAPPDATA%\FoldingHub"
set "REALHOME=%USERPROFILE%"
set "FOLDINGHUB_GENOME_DIR=%REALHOME%\.folding_hub_genomes\hg38"
set "FOLDINGHUB_TOOLS_DIR=%REALHOME%\.folding_hub_tools"
if not exist "%FH%\second-identity" mkdir "%FH%\second-identity"
set "USERPROFILE=%FH%\second-identity"
"%FH%\venv\Scripts\python.exe" "%FH%\worker.py" --server https://foldinghub.org --syndrome "Prader-Willi syndrome" --work crispr --no-yield
pause
