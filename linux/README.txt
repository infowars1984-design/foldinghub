LINUX
foldinghub-server-linux   The server (one file, has a window). Run it on the computer that hosts the site.
foldinghub-helper-linux   The volunteer app. Put it in the server's downloads folder so visitors can get it from the Downloads page.
start-server.sh           Starts the server from ../source without the built programs. Run with: bash start-server.sh  (needs python3 and python3-venv)

IMPORTANT: the two programs here were built on Ubuntu 24.04 and need glibc 2.39 or newer. They did NOT start on Ubuntu 22.04 (glibc 2.35) when tested.
If yours is older, use start-server.sh instead (tested and working on Ubuntu 22.04), or build the programs on GitHub: the workflow in source/.github now builds the Linux programs on Ubuntu 22.04, which runs on 22.04 and newer.
Make the programs runnable first: chmod +x foldinghub-server-linux foldinghub-helper-linux
