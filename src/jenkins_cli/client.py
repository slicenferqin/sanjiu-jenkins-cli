"""Jenkins REST API client using httpx."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from jenkins_cli.config import JenkinsConfig


class JenkinsError(Exception):
    """Base exception for Jenkins API errors."""


class AuthenticationError(JenkinsError):
    """Raised when authentication fails (HTTP 401/403)."""


class JobNotFoundError(JenkinsError):
    """Raised when a job is not found (HTTP 404)."""


class BuildError(JenkinsError):
    """Raised when a build operation fails."""


class QueueTimeoutError(JenkinsError):
    """Raised when waiting for a queued build times out."""


def _encode_job_name(name: str) -> str:
    """URL-encode a job name, preserving path separators."""
    return quote(name, safe="")


def _format_timestamp(ts_ms: int | None) -> str | None:
    """Convert Jenkins epoch-ms timestamp to ISO format string."""
    if ts_ms is None:
        return None
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _format_duration(ms: int | None) -> str | None:
    """Convert milliseconds to human-readable duration."""
    if ms is None:
        return None
    seconds = ms // 1000
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    remaining = seconds % 60
    return f"{minutes}m{remaining}s"


class JenkinsClient:
    """Jenkins REST API client.

    All public methods return structured dicts/lists ready for JSON output.
    POST methods automatically handle CSRF crumb.
    """

    def __init__(self, config: JenkinsConfig) -> None:
        self.config = config
        self._client = httpx.Client(
            base_url=config.url,
            auth=(config.user, config.token),
            timeout=30.0,
            follow_redirects=True,
        )
        self._crumb: dict[str, str] | None = None
        self._crumb_fetched = False

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JenkinsClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ── Internal helpers ──────────────────────────────────────────────

    def _get_crumb(self) -> dict[str, str] | None:
        """Fetch CSRF crumb. Returns None if crumb is disabled."""
        if self._crumb_fetched:
            return self._crumb
        try:
            resp = self._client.get("/crumbIssuer/api/json")
            resp.raise_for_status()
            data = resp.json()
            self._crumb = {data["crumbRequestField"]: data["crumb"]}
        except (httpx.HTTPStatusError, KeyError):
            self._crumb = None
        self._crumb_fetched = True
        return self._crumb

    def _post(self, path: str, **kwargs: Any) -> httpx.Response:
        """POST with automatic CSRF crumb handling."""
        crumb = self._get_crumb()
        headers = kwargs.pop("headers", {})
        if crumb:
            headers.update(crumb)
        try:
            resp = self._client.post(path, headers=headers, **kwargs)
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403):
                raise AuthenticationError(
                    f"Authentication failed (HTTP {e.response.status_code}).\n"
                    f"Check JENKINS_USER and JENKINS_TOKEN.\n"
                    f"Regenerate token at: {self.config.url}/me/configure"
                ) from e
            raise

    def _get_json(self, path: str, **params: Any) -> Any:
        """GET JSON from Jenkins API with error handling."""
        try:
            resp = self._client.get(path, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403):
                raise AuthenticationError(
                    f"Authentication failed (HTTP {e.response.status_code}).\n"
                    f"Check JENKINS_USER and JENKINS_TOKEN.\n"
                    f"Regenerate token at: {self.config.url}/me/configure"
                ) from e
            if e.response.status_code == 404:
                raise JobNotFoundError(
                    f"Not found: {path}\n"
                    "Check if the job name is correct. Use 'sj-cicd list' to search."
                ) from e
            raise

    # ── Public API methods ────────────────────────────────────────────

    def verify_auth(self) -> dict[str, Any]:
        """Verify authentication and return current user info."""
        data = self._get_json("/me/api/json")
        return {
            "user": data.get("id"),
            "fullName": data.get("fullName"),
            "url": data.get("absoluteUrl"),
        }

    def list_jobs(self, filter_pattern: str = "") -> list[dict[str, Any]]:
        """List all Jenkins jobs, optionally filtered by name pattern.

        Args:
            filter_pattern: Regex pattern to filter job names (case-insensitive).
        """
        data = self._get_json(
            "/api/json",
            tree="jobs[name,url,color,buildable,_class]",
        )
        jobs = data.get("jobs", [])

        if filter_pattern:
            regex = re.compile(filter_pattern, re.IGNORECASE)
            jobs = [j for j in jobs if regex.search(j.get("name", ""))]

        return [
            {
                "name": j["name"],
                "type": "pipeline"
                if "workflow" in j.get("_class", "").lower()
                else "freestyle",
                "buildable": j.get("buildable"),
                "status": j.get("color"),
            }
            for j in jobs
        ]

    def get_job_info(self, name: str) -> dict[str, Any]:
        """Get detailed job information including build parameters."""
        encoded = _encode_job_name(name)
        data = self._get_json(f"/job/{encoded}/api/json")

        # Extract parameter definitions
        parameters = []
        for prop in data.get("property", []):
            for param_def in prop.get("parameterDefinitions", []):
                param = {
                    "name": param_def.get("name"),
                    "type": param_def.get("type", "").replace("Definition", ""),
                    "description": param_def.get("description", ""),
                    "defaultValue": param_def.get("defaultParameterValue", {}).get(
                        "value"
                    ),
                }
                # Add choices for ChoiceParameter
                if "choices" in param_def:
                    param["choices"] = param_def["choices"]
                # Add git branches for GitParameter
                if "allValueItems" in param_def:
                    param["choices"] = [
                        v["value"]
                        for v in param_def["allValueItems"].get("values", [])
                    ]
                parameters.append(param)

        last_build = data.get("lastBuild")
        return {
            "name": data["name"],
            "url": data.get("url"),
            "buildable": data.get("buildable"),
            "lastBuild": last_build.get("number") if last_build else None,
            "inQueue": data.get("inQueue"),
            "parameters": parameters,
        }

    def trigger_build(self, name: str, params: dict[str, str] | None = None) -> int:
        """Trigger a build and return the queue item ID.

        Args:
            name: Job name.
            params: Build parameters as key-value pairs.

        Returns:
            Queue item ID for tracking.

        Raises:
            BuildError: If the build trigger fails or no queue ID returned.
        """
        encoded = _encode_job_name(name)

        if params:
            resp = self._post(
                f"/job/{encoded}/buildWithParameters",
                params=params,
                follow_redirects=False,
            )
        else:
            resp = self._post(
                f"/job/{encoded}/build",
                follow_redirects=False,
            )

        # Extract queue item ID from Location header
        # Location format: https://jenkins.example.com/queue/item/12345/
        location = resp.headers.get("location", "")
        match = re.search(r"/queue/item/(\d+)", location)
        if match:
            return int(match.group(1))

        raise BuildError(
            f"Build triggered but no queue ID returned.\n"
            f"Response status: {resp.status_code}\n"
            f"Location header: {location}"
        )

    def get_queue_item(self, queue_id: int) -> dict[str, Any]:
        """Get queue item status."""
        data = self._get_json(f"/queue/item/{queue_id}/api/json")
        executable = data.get("executable")
        return {
            "id": data.get("id"),
            "buildNumber": executable.get("number") if executable else None,
            "cancelled": data.get("cancelled", False),
            "why": data.get("why"),
            "inQueueSince": _format_timestamp(data.get("inQueueSince")),
        }

    def wait_for_build(
        self, name: str, queue_id: int, *, timeout: int = 120, interval: int = 5
    ) -> int:
        """Wait for a queued item to become a running build.

        Args:
            name: Job name (for error messages).
            queue_id: Queue item ID from trigger_build().
            timeout: Maximum wait time in seconds.
            interval: Polling interval in seconds.

        Returns:
            Build number.

        Raises:
            QueueTimeoutError: If the build doesn't start within timeout.
            BuildError: If the build is cancelled.
        """
        elapsed = 0
        while elapsed < timeout:
            try:
                item = self.get_queue_item(queue_id)
            except JenkinsError:
                time.sleep(interval)
                elapsed += interval
                continue

            if item["buildNumber"] is not None:
                return item["buildNumber"]

            if item["cancelled"]:
                raise BuildError(f"Build for {name} was cancelled in queue.")

            time.sleep(interval)
            elapsed += interval

        raise QueueTimeoutError(
            f"Build for {name} did not start within {timeout}s.\n"
            f"Queue ID: {queue_id}\n"
            "The executor may be busy. Check Jenkins dashboard."
        )

    def get_build_status(
        self, name: str, number: int | str = "lastBuild"
    ) -> dict[str, Any]:
        """Get build status information."""
        encoded = _encode_job_name(name)
        data = self._get_json(f"/job/{encoded}/{number}/api/json")

        return {
            "job": name,
            "number": data.get("number"),
            "result": data.get("result"),
            "building": data.get("building"),
            "duration": _format_duration(data.get("duration")),
            "estimatedDuration": _format_duration(data.get("estimatedDuration")),
            "timestamp": _format_timestamp(data.get("timestamp")),
            "url": data.get("url"),
        }

    def get_build_history(
        self, name: str, count: int = 10
    ) -> list[dict[str, Any]]:
        """Get recent build history for a job."""
        encoded = _encode_job_name(name)
        data = self._get_json(
            f"/job/{encoded}/api/json",
            tree=f"builds[number,url,result,timestamp,duration]{{0,{count}}}",
        )

        return [
            {
                "number": b.get("number"),
                "result": b.get("result"),
                "timestamp": _format_timestamp(b.get("timestamp")),
                "duration": _format_duration(b.get("duration")),
            }
            for b in data.get("builds", [])
        ]

    def get_console_log(self, name: str, number: int) -> str:
        """Get complete console output for a build."""
        encoded = _encode_job_name(name)
        resp = self._client.get(f"/job/{encoded}/{number}/consoleText")
        resp.raise_for_status()
        return resp.text

    def stream_log(
        self, name: str, number: int, *, interval: float = 2.0
    ) -> Iterator[str]:
        """Stream console log progressively.

        Yields new log text as it becomes available.

        Args:
            name: Job name.
            number: Build number.
            interval: Polling interval in seconds.
        """
        encoded = _encode_job_name(name)
        offset = 0

        while True:
            resp = self._client.get(
                f"/job/{encoded}/{number}/logText/progressiveText",
                params={"start": offset},
            )
            resp.raise_for_status()

            text = resp.text
            if text:
                yield text

            # Update offset from response header
            new_offset = resp.headers.get("X-Text-Size")
            if new_offset:
                offset = int(new_offset)

            # Check if more data is coming
            more_data = resp.headers.get("X-More-Data", "").lower()
            if more_data != "true":
                break

            time.sleep(interval)

    def stop_build(self, name: str, number: int) -> None:
        """Stop a running build."""
        encoded = _encode_job_name(name)
        self._post(f"/job/{encoded}/{number}/stop")
