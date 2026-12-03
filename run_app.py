"""Tony Ford's Quick Launch. By Anthony W. Ford, Jr. (Tony Ford) & AI Team."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from qlaunch import gui
    gui.main()
