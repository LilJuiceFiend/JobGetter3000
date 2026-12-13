"""Private local-only entrypoint for the Pass 6.5 launcher."""
import os
import runpy
import sys

if __name__ == "__main__":
    for key in ("JOBGETTER_CLOUD_SUMMARY", "GEMINI_API_KEY", "LLM_API_KEY",
                "OPENAI_API_KEY", "LLM_URL", "USAJOBS_API_KEY", "USAJOBS_EMAIL",
                "ADZUNA_APP_ID", "ADZUNA_APP_KEY"):
        os.environ[key] = ""
    module = sys.argv[1]
    if module not in {"applypilot.jobgetter_gui", "applypilot.jobgetter_benchmark"}:
        raise SystemExit("Unsupported Pass 6.5 entrypoint")
    sys.argv = sys.argv[1:]
    runpy.run_module(module, run_name="__main__")
