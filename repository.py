import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

GITHUB_REPOSITORY = re.compile(
    r"https://github\.com/([a-zA-Z0-9][a-zA-Z0-9-]{0,38})/([a-zA-Z0-9_.-]{1,100})/?"
)


def git_environment():
    return {
        **{key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")},
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_ALLOW_PROTOCOL": "https",
    }


def github_enabled() -> bool:
    return os.environ.get("SPECMIND_ALLOW_GITHUB", "1") == "1"


def github_repository(source: str) -> tuple[str, str] | None:
    if "://" not in source:
        return None
    match = GITHUB_REPOSITORY.fullmatch(source)
    if match:
        owner, name = match.groups()
        name = name.removesuffix(".git")
        if name not in {"", ".", ".."}:
            return f"https://github.com/{owner}/{name}.git", f"{owner}/{name}"
    raise ValueError("Use a public GitHub repository URL like https://github.com/owner/repo or a local directory.")


def index_repository(source: str, build, *, progress: bool = False) -> int:
    remote = github_repository(source)
    if remote is None:
        return build(source, progress=progress)
    if not github_enabled():
        raise ValueError("GitHub downloads are disabled on this host. Use a local checkout.")

    url, label = remote
    with TemporaryDirectory(prefix="specmind-") as directory:
        checkout = str(Path(directory) / "repo")
        environment = git_environment()
        try:
            subprocess.run(
                ["git", "-c", "http.followRedirects=false", "clone", "--depth=1",
                 "--single-branch", "--template=", "--", url, checkout],
                cwd=directory, env=environment, capture_output=True, timeout=120, check=True,
            )
            commit = subprocess.run(
                ["git", "-C", checkout, "rev-parse", "--verify", "HEAD"],
                env=environment, capture_output=True, text=True, timeout=10, check=True,
            ).stdout.strip()
        except FileNotFoundError as exc:
            raise ValueError("Install Git on the SpecMind server to index GitHub repositories.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("The GitHub download timed out. Try again or index a local clone.") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError("Could not download the repository. Check the URL, public access, and server connection to GitHub.") from exc
        return build(checkout, progress=progress, source_label=label, commit_sha=commit)
