"""Explicit setup action only; the daily pipeline never downloads a model."""
import os
from pathlib import Path
import subprocess
from paperprep.config import load_config
from paperprep.ollama_client import OllamaClient

config = load_config(Path(__file__).resolve().parents[1] / "config.yaml")["llm"]
OllamaClient(config)  # Validate loopback URL before passing it to the CLI.
if "cloud" in config["model"]:
    raise SystemExit("Choose a local model before setup.")
env = os.environ.copy()
env["OLLAMA_HOST"] = config["base_url"]
env["OLLAMA_NO_CLOUD"] = "1"
subprocess.run(["ollama", "pull", config["model"]], check=True, env=env)
