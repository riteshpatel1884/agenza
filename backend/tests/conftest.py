import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))   # project root (agent.py, tools.py, ...)
sys.path.insert(0, HERE)                    # tests/helpers.py
