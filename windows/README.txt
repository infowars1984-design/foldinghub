WINDOWS
Keep this folder next to the "source" and "tests" folders; the scripts here work on them.

FoldingHubServer.exe   The server in one file, with a window and buttons. No Python needed. Built on Windows 11 and started; the site loaded. The window buttons were not clicked in testing.
FoldingHubHelper.exe   The volunteer app. Put it in the server's downloads folder so the Downloads page offers it to Windows visitors. Built, but not yet run.
   (Windows may warn that the publisher is unknown, because the programs are not signed. More info, then Run anyway.)

start-server.bat       Starts the server from source (needs Python 3). Tested on Windows 11 with Python 3.15.
build-windows.bat      Rebuilds both programs, and the installer if Inno Setup is installed (winget install -e --id JRSoftware.InnoSetup). Tested: both .exe files built.
run-e2e.bat            Real end-to-end check: private server + two workers + one real CRISPR job on chr21 (downloads ~12 MB). Passed on Windows 11. Results in e2e-log.txt.
run-tests.bat          Runs the test suites on this PC. Results in test-log.txt and test-out. Run start-server.bat once first.
test-all.bat           Tests and build in one go.
SERVER-ON-WINDOWS.md   Full guide to running the server on Windows.
