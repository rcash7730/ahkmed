"""OS-isolated Python worker backed by nsjail; fail closed if unconfigured.

The worker requires an administrator-provisioned, root-owned, read-only rootfs
containing /usr/bin/python3. No application files or host directories are mounted.
"""
from dataclasses import dataclass
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import time


@dataclass
class SandboxResult:
    ok: bool
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    returncode: int | None = None


class PythonSandbox:
    def __init__(self, *, timeout_seconds=3, memory_mb=128, output_limit=16000,
                 rootfs=None, nsjail_path=None):
        self.timeout_seconds = max(1, min(int(timeout_seconds), 30))
        self.memory_mb = max(32, min(int(memory_mb), 512))
        self.output_limit = max(1024, min(int(output_limit), 65536))
        configured_rootfs = rootfs or os.environ.get("AHKMED_PYTHON_ROOTFS")
        self.rootfs = os.path.realpath(configured_rootfs) if configured_rootfs else None
        self.nsjail_path = (
            nsjail_path
            or os.environ.get("AHKMED_NSJAIL_PATH")
            or shutil.which("nsjail")
        )
        self.uid_mapping = os.environ.get(
            "AHKMED_NSJAIL_UID_MAPPING", "65534:100000:1"
        )
        self.gid_mapping = os.environ.get(
            "AHKMED_NSJAIL_GID_MAPPING", "65534:100000:1"
        )

    @staticmethod
    def _valid_mapping(mapping):
        if not isinstance(mapping, str) or not re.fullmatch(r"\d+:\d+:1", mapping):
            return False
        inside_id, outside_id, _ = (int(part) for part in mapping.split(":"))
        return inside_id == 65534 and outside_id > 0

    def _configuration_error(self):
        if not self.nsjail_path or not os.path.isfile(self.nsjail_path) or not os.access(self.nsjail_path, os.X_OK):
            return "Python execution is disabled: nsjail is not installed or executable."
        if not self._valid_mapping(self.uid_mapping) or not self._valid_mapping(self.gid_mapping):
            return "Python execution is disabled: UID/GID mappings must map inside ID 65534 to one configured subordinate host ID."
        if not self.rootfs or not os.path.isdir(self.rootfs):
            return "Python execution is disabled: an administrator-provisioned rootfs is required."
        try:
            info = os.stat(self.rootfs)
            flags = os.statvfs(self.rootfs).f_flag
            readonly_flag = getattr(os, "ST_RDONLY", 1)
            if info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022:
                return "Python execution is disabled: rootfs must be root-owned and not group/world-writable."
            if not flags & readonly_flag:
                return "Python execution is disabled: rootfs must be mounted read-only."
            if not os.path.isfile(os.path.join(self.rootfs, "usr/bin/python3")):
                return "Python execution is disabled: rootfs lacks /usr/bin/python3."
        except OSError:
            return "Python execution is disabled: rootfs could not be verified."
        return None

    def _build_command(self, code):
        # No shell, host bind mounts, inherited application environment, or
        # writable host paths. nsjail creates the namespaces and tmpfs scratch.
        return [
            self.nsjail_path,
            "--mode", "o",
            "--chroot", self.rootfs,
            "--uid_mapping", self.uid_mapping,
            "--gid_mapping", self.gid_mapping,
            # The explicit UID/GID mappings above also select the inside IDs.
            # Do not add --user/--group: nsjail treats those as additional mappings
            # to the invoking host UID/GID, creating duplicate inside-ID entries.
            # Let the parent watchdog fire first so it can return a precise
            # wall-clock timeout error instead of nsjail's generic signal exit.
            "--time_limit", str(self.timeout_seconds + 1),
            "--rlimit_as", str(self.memory_mb),
            "--rlimit_cpu", str(self.timeout_seconds),
            # nsjail 3.6 interprets rlimit_fsize in megabytes, not bytes.
            "--rlimit_fsize", "1",
            "--rlimit_nofile", "32",
            "--disable_proc",
            "--iface_no_lo",
            "--tmpfsmount", "/tmp",
            "--cwd", "/tmp",
            "--quiet",
            "--",
            "/usr/bin/python3", "-I", "-S", "-c", code,
        ]

    def run(self, code: str) -> SandboxResult:
        if not isinstance(code, str) or not code.strip():
            return SandboxResult(False, error="Code must be a non-empty string")
        if len(code) > 20000:
            return SandboxResult(False, error="Code exceeds 20,000 characters")
        config_error = self._configuration_error()
        if config_error:
            return SandboxResult(False, error=config_error)

        process = None
        selector = selectors.DefaultSelector()
        stdout = bytearray()
        stderr = bytearray()
        deadline = time.monotonic() + self.timeout_seconds
        try:
            process = subprocess.Popen(
                self._build_command(code),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd="/",
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                close_fds=True,
                start_new_session=True,
            )
            selector.register(process.stdout, selectors.EVENT_READ, stdout)
            selector.register(process.stderr, selectors.EVENT_READ, stderr)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Python worker exceeded its wall-clock deadline")
                for key, _ in selector.select(min(remaining, 0.1)):
                    chunk = os.read(key.fileobj.fileno(), 4096)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    target = key.data
                    if len(stdout) + len(stderr) + len(chunk) > self.output_limit:
                        raise BufferError("Python worker output exceeded configured limit")
                    target.extend(chunk)
            returncode = process.wait(timeout=max(0.1, deadline - time.monotonic()))
            out = stdout.decode("utf-8", errors="replace")
            err = stderr.decode("utf-8", errors="replace")
            return SandboxResult(returncode == 0, out, err,
                                 None if returncode == 0 else "Python worker returned a non-zero exit status",
                                 returncode)
        except (TimeoutError, subprocess.TimeoutExpired):
            if process is not None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            return SandboxResult(False, stdout.decode("utf-8", "replace"),
                                 stderr.decode("utf-8", "replace"),
                                 "Python worker timed out")
        except BufferError as exc:
            if process is not None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            return SandboxResult(False, stdout.decode("utf-8", "replace"),
                                 stderr.decode("utf-8", "replace"), str(exc))
        except OSError as exc:
            if process is not None and process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            return SandboxResult(False, stdout.decode("utf-8", "replace"),
                                 stderr.decode("utf-8", "replace"),
                                 "Unable to start isolated Python worker: " + str(exc))
        finally:
            selector.close()
            if process is not None:
                for stream in (process.stdout, process.stderr):
                    if stream and not stream.closed:
                        stream.close()
