"""Run the StreamAI studio on your own machine for testing.

    python run_local.py

Opens the admin dashboard at http://localhost:7860. Set your stream key in the
dashboard, add songs / upload a CSV, download, bake, then Start.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from streamai.config import detect_env
from streamai.main import run

if __name__ == "__main__":
    print("local env:", detect_env())
    run(port=7860, share=False)
