"""Click CLI entry point for Jenkins CI/CD operations."""

from __future__ import annotations

import json
import sys
import time
from typing import Any

import click

from jenkins_cli.client import (
    AuthenticationError,
    BuildError,
    JenkinsClient,
    JenkinsError,
    JobNotFoundError,
    QueueTimeoutError,
)
from jenkins_cli.config import ConfigError, load_config


def _output(data: Any, as_json: bool = True) -> None:
    """Output data as JSON or plain text."""
    if as_json:
        click.echo(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        click.echo(data)


def _error(msg: str) -> None:
    """Output error message to stderr and exit."""
    click.echo(click.style(f"Error: {msg}", fg="red"), err=True)
    sys.exit(1)


def _get_client() -> JenkinsClient:
    """Create a JenkinsClient, handling config errors."""
    try:
        config = load_config()
    except ConfigError as e:
        _error(str(e))
    return JenkinsClient(config)


@click.group()
@click.version_option(package_name="yw-jenkins-cli")
def cli() -> None:
    """Jenkins CI/CD CLI tool for cicd.ywwl.com.

    Manage builds, deployments, and monitoring via Jenkins REST API.
    """


@cli.command()
def auth() -> None:
    """Verify authentication configuration."""
    client = _get_client()
    try:
        with client:
            info = client.verify_auth()
        click.echo(click.style("✓ Authentication successful", fg="green"))
        _output(info)
    except AuthenticationError as e:
        _error(str(e))


@cli.command("list")
@click.argument("filter", required=False, default="")
def list_jobs(filter: str) -> None:
    """List Jenkins jobs, optionally filtered by name pattern.

    FILTER is a regex pattern to match job names (case-insensitive).

    Examples:

        yw-cicd list              # all jobs

        yw-cicd list DEV-WEB      # jobs matching DEV-WEB

        yw-cicd list "e-commerce"  # jobs matching e-commerce
    """
    client = _get_client()
    try:
        with client:
            jobs = client.list_jobs(filter)
        _output(jobs)
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
def info(job: str) -> None:
    """Show job details and build parameters.

    JOB is the Jenkins job name (supports Chinese names).

    Examples:

        yw-cicd info DEV-WEB-xiaoy-zhibo-wx

        yw-cicd info "cdn刷新"
    """
    client = _get_client()
    try:
        with client:
            data = client.get_job_info(job)
        _output(data)
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
@click.argument("params", nargs=-1)
@click.option(
    "--wait/--no-wait",
    default=True,
    help="Wait for the build to complete. Default: --wait",
)
@click.option(
    "--follow-log",
    is_flag=True,
    default=False,
    help="Stream build log in real-time (implies --wait).",
)
@click.option(
    "--timeout",
    default=120,
    type=int,
    help="Queue wait timeout in seconds. Default: 120",
)
def build(
    job: str,
    params: tuple[str, ...],
    wait: bool,
    follow_log: bool,
    timeout: int,
) -> None:
    """Trigger a build with optional parameters.

    PARAMS are KEY=VALUE pairs for build parameters.

    Examples:

        yw-cicd build DEV-WEB-xiaoy-zhibo-wx ENV=test BranchName=master

        yw-cicd build DEV-WEB-xiaoy-zhibo-wx ENV=dev --follow-log

        yw-cicd build DEV-WEB-xiaoy-zhibo-wx --no-wait
    """
    # Parse KEY=VALUE params
    build_params: dict[str, str] = {}
    for p in params:
        if "=" not in p:
            _error(f"Invalid parameter format: '{p}'. Expected KEY=VALUE.")
        key, _, value = p.partition("=")
        build_params[key] = value

    if follow_log:
        wait = True

    client = _get_client()
    try:
        with client:
            # Step 1: Trigger build
            click.echo(
                click.style(f"→ Triggering build: {job}", fg="cyan"), err=True
            )
            if build_params:
                click.echo(
                    click.style(
                        f"  Parameters: {json.dumps(build_params, ensure_ascii=False)}",
                        fg="cyan",
                    ),
                    err=True,
                )

            queue_id = client.trigger_build(
                job, build_params if build_params else None
            )
            click.echo(
                click.style(f"  Queue ID: {queue_id}", fg="cyan"), err=True
            )

            if not wait:
                _output({"status": "queued", "queueId": queue_id, "job": job})
                return

            # Step 2: Wait for build to start
            click.echo(
                click.style("→ Waiting for build to start...", fg="cyan"),
                err=True,
            )
            build_number = client.wait_for_build(job, queue_id, timeout=timeout)
            click.echo(
                click.style(f"  Build #{build_number} started", fg="cyan"),
                err=True,
            )

            # Step 3: Follow log or poll status
            if follow_log:
                click.echo(
                    click.style("→ Streaming build log:", fg="cyan"), err=True
                )
                click.echo("─" * 60, err=True)
                for chunk in client.stream_log(job, build_number):
                    click.echo(chunk, nl=False)
                click.echo("\n" + "─" * 60, err=True)
            else:
                # Poll status
                click.echo(
                    click.style("→ Monitoring build...", fg="cyan"), err=True
                )
                while True:
                    status = client.get_build_status(job, build_number)
                    if not status["building"]:
                        break
                    click.echo(
                        click.style(
                            f"  Building... (elapsed: {status['duration']})",
                            fg="yellow",
                        ),
                        err=True,
                    )
                    time.sleep(10)

            # Step 4: Final result
            final_status = client.get_build_status(job, build_number)
            result = final_status["result"]
            if result == "SUCCESS":
                click.echo(
                    click.style(
                        f"✓ Build #{build_number} succeeded ({final_status['duration']})",
                        fg="green",
                    ),
                    err=True,
                )
            else:
                click.echo(
                    click.style(
                        f"✗ Build #{build_number} {result} ({final_status['duration']})",
                        fg="red",
                    ),
                    err=True,
                )
            _output(final_status)

    except QueueTimeoutError as e:
        _error(str(e))
    except BuildError as e:
        _error(str(e))
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
@click.argument("number", default="lastBuild")
def status(job: str, number: str) -> None:
    """Show build status.

    NUMBER is the build number, defaults to the last build.

    Examples:

        yw-cicd status DEV-WEB-xiaoy-zhibo-wx        # last build

        yw-cicd status DEV-WEB-xiaoy-zhibo-wx 42      # specific build
    """
    client = _get_client()
    try:
        with client:
            data = client.get_build_status(job, int(number) if number.isdigit() else number)
        _output(data)
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
@click.option(
    "-n", "--count", default=10, type=int, help="Number of builds to show. Default: 10"
)
def history(job: str, count: int) -> None:
    """Show recent build history.

    Examples:

        yw-cicd history DEV-WEB-xiaoy-zhibo-wx

        yw-cicd history DEV-WEB-xiaoy-zhibo-wx -n 5
    """
    client = _get_client()
    try:
        with client:
            builds = client.get_build_history(job, count)
        _output(builds)
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
@click.argument("number", type=int)
@click.option(
    "--follow", is_flag=True, default=False, help="Stream log in real-time."
)
def log(job: str, number: int, follow: bool) -> None:
    """Get build console log.

    Examples:

        yw-cicd log DEV-WEB-xiaoy-zhibo-wx 10

        yw-cicd log DEV-WEB-xiaoy-zhibo-wx 10 --follow
    """
    client = _get_client()
    try:
        with client:
            if follow:
                for chunk in client.stream_log(job, number):
                    click.echo(chunk, nl=False)
            else:
                text = client.get_console_log(job, number)
                click.echo(text)
    except JenkinsError as e:
        _error(str(e))


@cli.command()
@click.argument("job")
@click.argument("number", type=int)
def stop(job: str, number: int) -> None:
    """Stop a running build.

    Examples:

        yw-cicd stop DEV-WEB-xiaoy-zhibo-wx 42
    """
    client = _get_client()
    try:
        with client:
            client.stop_build(job, number)
        click.echo(click.style(f"✓ Stop request sent for {job} #{number}", fg="green"))
    except JenkinsError as e:
        _error(str(e))
