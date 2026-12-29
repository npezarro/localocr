import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from localocr.__main__ import main

    code = main()
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.flush()
    os._exit(code or 0)  # don't wait for a page still being read in the background
