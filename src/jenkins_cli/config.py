"""Authentication and configuration management for Jenkins CLI."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILE = Path.home() / ".jenkins-cli"


class ConfigError(Exception):
    """Raised when authentication configuration is missing or invalid."""


@dataclass
class JenkinsConfig:
    """Jenkins connection configuration."""

    url: str = field(default="")
    user: str = field(default="")
    token: str = field(default="")

    @property
    def is_valid(self) -> bool:
        return bool(self.url and self.user and self.token)


def _load_from_env() -> JenkinsConfig | None:
    """Load credentials from environment variables."""
    user = os.environ.get("JENKINS_USER", "")
    token = os.environ.get("JENKINS_TOKEN", "")
    url = os.environ.get("JENKINS_URL", "")
    if user and token and url:
        return JenkinsConfig(url=url.rstrip("/"), user=user, token=token)
    return None


def _load_from_file() -> JenkinsConfig | None:
    """Load credentials from ~/.jenkins-cli config file.

    File format (simple key=value, one per line):
        JENKINS_URL=https://your-jenkins.example.com
        JENKINS_USER=your-username
        JENKINS_TOKEN=your-api-token
    """
    if not CONFIG_FILE.exists():
        return None

    values: dict[str, str] = {}
    for line in CONFIG_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()

    url = values.get("JENKINS_URL", "")
    user = values.get("JENKINS_USER", "")
    token = values.get("JENKINS_TOKEN", "")
    if url and user and token:
        return JenkinsConfig(url=url.rstrip("/"), user=user, token=token)
    return None


def load_config() -> JenkinsConfig:
    """Load Jenkins configuration with priority: env vars > config file.

    Raises:
        ConfigError: If no valid credentials are found.
    """
    # Priority 1: environment variables
    config = _load_from_env()
    if config:
        return config

    # Priority 2: config file
    config = _load_from_file()
    if config:
        return config

    # No credentials found
    raise ConfigError(
        "Jenkins credentials not found.\n\n"
        "Set up authentication using one of these methods:\n\n"
        "  Method 1 - Environment variables:\n"
        '    export JENKINS_URL="https://your-jenkins.example.com"\n'
        '    export JENKINS_USER="your-username"\n'
        '    export JENKINS_TOKEN="your-api-token"\n\n'
        f"  Method 2 - Config file ({CONFIG_FILE}):\n"
        "    JENKINS_URL=https://your-jenkins.example.com\n"
        "    JENKINS_USER=your-username\n"
        "    JENKINS_TOKEN=your-api-token\n\n"
        "To create an API token, visit:\n"
        "  <your-jenkins-url>/me/configure\n"
        "  → API Token section → Add new Token"
    )
