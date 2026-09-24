"""Run the platform. `python serve.py` -> http://127.0.0.1:8080"""
import os
import sys

import uvicorn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if __name__ == "__main__":
    uvicorn.run("api.server:app", host="127.0.0.1", port=8080, log_level="info")
