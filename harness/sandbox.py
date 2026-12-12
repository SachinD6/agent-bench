import base64
import binascii
import shlex
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath


class SandboxError(RuntimeError):
    pass


def _default_run_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class SandboxConfig:
    image: str
    run_id: str = field(default_factory=_default_run_id)
    network: str = "none"
    cpus: str = "2"
    memory: str = "1g"
    command_timeout: int = 300


@dataclass(frozen=True)
class CommandResult:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


class Sandbox:
    def __init__(self, config: SandboxConfig) -> None:
        self.config = config

    @property
    def container_name(self) -> str:
        return f"agent-bench-{self.config.run_id}"

    def __enter__(self) -> "Sandbox":
        cfg = self.config
        args = [
            "docker",
            "run",
            "-d",
            "--name",
            self.container_name,
            "--network",
            cfg.network,
            "--cpus",
            cfg.cpus,
            "--memory",
            cfg.memory,
            "--workdir",
            "/app",
            cfg.image,
            "sleep",
            "infinity",
        ]
        try:
            done = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=cfg.command_timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"failed to start sandbox: {exc}") from exc
        if done.returncode != 0:
            raise SandboxError(
                f"failed to start sandbox: {_as_text(done.stderr).strip()}"
            )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            subprocess.run(
                ["docker", "rm", "-f", self.container_name],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except Exception:  # best effort cleanup
            pass

    def run(
        self, command: str, timeout: int | None = None
    ) -> CommandResult:
        effective = (
            self.config.command_timeout if timeout is None else timeout
        )
        args = [
            "docker",
            "exec",
            "-w",
            "/app",
            self.container_name,
            "sh",
            "-lc",
            command,
        ]
        try:
            done = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=effective,
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                exit_code=None,
                stdout=_as_text(exc.stdout),
                stderr=_as_text(exc.stderr),
                timed_out=True,
            )
        return CommandResult(
            exit_code=done.returncode,
            stdout=_as_text(done.stdout),
            stderr=_as_text(done.stderr),
            timed_out=False,
        )

    def copy_in(self, host_path, container_path) -> None:
        parent = PurePosixPath(str(container_path)).parent
        mkdir = self.run(f"mkdir -p {shlex.quote(str(parent))}")
        if not mkdir.ok:
            raise SandboxError(
                f"mkdir failed for {parent}: {mkdir.stderr.strip()}"
            )
        args = [
            "docker",
            "cp",
            str(host_path),
            f"{self.container_name}:{container_path}",
        ]
        try:
            done = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=self.config.command_timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"docker cp failed: {exc}") from exc
        if done.returncode != 0:
            raise SandboxError(
                f"docker cp failed: {_as_text(done.stderr).strip()}"
            )

    def read_text(self, container_path) -> str:
        result = self.run(
            f"base64 -w0 -- {shlex.quote(str(container_path))}"
        )
        if result.timed_out:
            raise SandboxError(f"read timed out: {container_path}")
        if not result.ok:
            raise SandboxError(
                f"read failed for {container_path}: "
                f"{result.stderr.strip()}"
            )
        try:
            encoded = result.stdout.strip().encode("ascii")
            return base64.b64decode(encoded, validate=True).decode(
                "utf-8"
            )
        except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
            raise SandboxError(
                f"read failed for {container_path}: {exc}"
            ) from exc

    def write_text(self, container_path, content) -> None:
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        )
        try:
            tmp.write(content)
        finally:
            tmp.close()
        try:
            self.copy_in(tmp.name, container_path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def apply_patch(self, diff_text: str) -> bool:
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".patch", delete=False
        )
        try:
            tmp.write(diff_text)
        finally:
            tmp.close()
        try:
            self.copy_in(tmp.name, "/tmp/agent.patch")
            result = self.run(
                "git apply --whitespace=nowarn /tmp/agent.patch"
            )
            return result.ok
        finally:
            Path(tmp.name).unlink(missing_ok=True)
