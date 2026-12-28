"""Run only the SIMULATED JobGetter application suite in a disposable workspace."""
import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true",help="Also run real Chromium against synthetic responses")
    args=parser.parse_args()
    repo=Path(__file__).resolve().parents[1]
    # Explicit fresh data directory; no use of the candidate's environment file.
    with TemporaryDirectory(prefix="jobgetter-SIMULATED-") as root:
        env={k:v for k,v in os.environ.items() if not k.startswith(("GEMINI_","LLM_","JOBGETTER_","APPLYPILOT_","OPENAI_","ANTHROPIC_"))}
        env["APPLYPILOT_DIR"]=root
        env["JOBGETTER_BROWSER_TEST"]="1" if args.browser else "0"
        print("SIMULATED ONLY — no real applications or employer network access",flush=True)
        return subprocess.call([sys.executable,"-m","pytest","-q","tests/test_jobgetter_simulator.py"],
                               cwd=repo,env=env)


if __name__=="__main__":
    raise SystemExit(main())
