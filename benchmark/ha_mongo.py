"""Host-side MongoDB HA probe for the local Compose project."""

import hashlib
import itertools
import json
import os
import queue
import subprocess
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

_ROOT = Path(__file__).resolve().parents[1]
_WORKER = Path(__file__).with_name("mongo_worker")
_SERVICES = ("mongodb", "mongodb-2", "mongodb-3")
_RPC_TIMEOUT = 2.0


class MongoProbeError(RuntimeError):
    """A failed probe operation; safe to report without logging credentials."""


def _docker(args, *, timeout=10):
    try:
        return subprocess.run(
            ["docker", *args], cwd=_ROOT, check=True, timeout=timeout,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise MongoProbeError(f"Docker {args[0]} failed (or timed out)") from None


def _compose_network():
    endpoint = os.environ.get("DOCKER_HOST")
    if not endpoint or os.environ.get("DOCKER_CONTEXT"):
        endpoint = _docker(["context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
    if not endpoint.startswith(("npipe:////./pipe/", "unix:///")):
        raise MongoProbeError("Mongo probe requires a local Docker socket or named pipe")

    ids = _docker([
        "compose", "--env-file", ".env", "-f", "docker-compose.yml",
        "ps", "--status", "running", "-q", *_SERVICES,
    ]).splitlines()
    if len(ids) != len(_SERVICES):
        raise MongoProbeError("Expected three running local Compose Mongo services")

    rows = _docker([
        "inspect", "--type", "container", "--format",
        "{{json .Config.Labels}}\t{{json .NetworkSettings.Networks}}", *ids,
    ]).splitlines()
    attached = {}
    projects = set()
    for row in rows:
        labels, networks = map(json.loads, row.split("\t"))
        service = labels.get("com.docker.compose.service")
        project = labels.get("com.docker.compose.project")
        workdir = labels.get("com.docker.compose.project.working_dir")
        if not project or not workdir or Path(workdir).resolve() != _ROOT:
            raise MongoProbeError("Mongo services are not from this Compose checkout")
        projects.add(project)
        attached[service] = {
            name for name, settings in networks.items()
            if service in (settings.get("Aliases") or [])
        }
    if len(projects) != 1 or set(attached) != set(_SERVICES):
        raise MongoProbeError("Could not identify three distinct Mongo Compose services")
    common = set.intersection(*attached.values())
    if not common:
        raise MongoProbeError("No shared Compose network with Mongo service aliases")
    project = projects.pop()
    owned = []
    for name in sorted(common):
        scope, labels = _docker([
            "network", "inspect", "--format", "{{.Scope}}\t{{json .Labels}}", name,
        ]).split("\t")
        labels = json.loads(labels) or {}
        if scope == "local" and labels.get("com.docker.compose.project") == project:
            if labels.get("com.docker.compose.network") == "default":
                return name
            owned.append(name)
    if len(owned) == 1:
        return owned[0]
    raise MongoProbeError("Could not identify a unique local Mongo Compose network")


def _worker_image():
    digest = hashlib.sha256()
    for name in ("Dockerfile", "worker.py"):
        digest.update((_WORKER / name).read_bytes())
    tag = f"biotrack-ha-mongo-worker:{digest.hexdigest()[:16]}"
    try:
        _docker(["image", "inspect", "--format", "{{.Id}}", tag])
    except MongoProbeError:
        _docker(["build", "--tag", tag, str(_WORKER)], timeout=300)
    return tag


class _WorkerRPC:
    def __init__(self, network, image):
        self.name = f"biotrack-ha-mongo-worker-{uuid4().hex}"
        self.pending = {}
        self.lock = threading.Lock()
        self.closed = False
        self.ids = itertools.count()
        self.outgoing = queue.Queue(maxsize=8)
        try:
            self.process = subprocess.Popen(
                ["docker", "run", "--rm", "--interactive", "--pull", "never",
                 "--name", self.name, "--network", network, "--read-only",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                 "--log-driver", "none", image],
                cwd=_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
            )
        except OSError:
            raise MongoProbeError("Could not launch Mongo probe worker") from None
        self.writer = threading.Thread(target=self._send, daemon=True)
        self.reader = threading.Thread(target=self._receive, daemon=True)
        self.writer.start()
        self.reader.start()

    def _disconnect(self):
        with self.lock:
            self.closed = True
            for future in self.pending.values():
                future.set_exception(MongoProbeError("Mongo probe worker disconnected"))
            self.pending.clear()

    def _send(self):
        try:
            with self.process.stdin as stream:
                while (line := self.outgoing.get()) is not None:
                    request_id, payload = line
                    with self.lock:
                        if request_id not in self.pending:
                            continue
                    stream.write(payload + "\n")
                    stream.flush()
        except (OSError, ValueError):
            self._disconnect()

    def _receive(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    reply = json.loads(line)
                    with self.lock:
                        future = self.pending.pop(reply["id"], None)
                        if future is not None:
                            future.set_result(reply)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            self._disconnect()

    def call(self, op, *, timeout=_RPC_TIMEOUT, **args):
        future = Future()
        request_id = next(self.ids)
        payload = json.dumps({"id": request_id, "op": op, "args": args}, ensure_ascii=True)
        with self.lock:
            if self.closed:
                raise MongoProbeError("Mongo probe worker disconnected")
            self.pending[request_id] = future
            try:
                self.outgoing.put_nowait((request_id, payload))
            except queue.Full:
                del self.pending[request_id]
                raise MongoProbeError("Mongo probe worker is busy") from None
        try:
            reply = future.result(timeout=timeout)
        except TimeoutError:
            raise MongoProbeError(f"Mongo {op} RPC timed out") from None
        finally:
            with self.lock:
                self.pending.pop(request_id, None)
        if not reply.get("ok"):
            # Only the worker's fixed error codes cross the protocol boundary.
            reason = reply.get("error")
            if reason not in {"timeout", "unavailable", "database error", "busy", "check failed"}:
                reason = "worker error"
            raise MongoProbeError(f"Mongo {op}: {reason}")
        return reply.get("result")

    def close(self):
        clean = False
        try:
            self.call("shutdown", timeout=1)
            clean = True
        except MongoProbeError:
            pass
        self._disconnect()
        try:
            try:
                self.outgoing.put(None, timeout=0.2)
                clean = self.process.wait(timeout=2) == 0 and clean
            except (queue.Full, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(timeout=2)
                clean = False
            if not clean:
                # Only the uniquely named worker may be removed, never a Compose service.
                try:
                    _docker(["rm", "--force", self.name], timeout=5)
                except MongoProbeError:
                    if _docker(["ps", "-aq", "--filter", f"name=^/{self.name}$"]):
                        raise
        finally:
            self.writer.join(timeout=0.25)
            self.reader.join(timeout=0.25)


class MongoProbe:
    """A context-managed, isolated probe. Join caller threads before leaving it."""

    def __init__(self):
        self._rpc = None
        self.collection_name = None

    def __enter__(self):
        if self._rpc is not None:
            raise MongoProbeError("Mongo probe is already active")
        env = dotenv_values(_ROOT / ".env")
        username, password = (
            os.environ.get(key, env.get(key)) for key in
            ("MONGO_INITDB_ROOT_USERNAME", "MONGO_INITDB_ROOT_PASSWORD")
        )
        if not username or not password:
            raise MongoProbeError("Mongo probe credentials are missing from the Compose environment")
        network = _compose_network()
        self.collection_name = f"_ha_mongo_probe_{uuid4().hex}"
        self._rpc = _WorkerRPC(network, _worker_image())
        seeded = False
        try:
            self._rpc.call(
                "init", timeout=15, username=username, password=password,
                collection=self.collection_name, services=_SERVICES,
            )
            seeded = True  # Even a timed-out seed could have been applied.
            self._rpc.call("seed")
            deadline = time.monotonic() + 5
            while not self._rpc.call("verified", probe_id="seed"):
                if time.monotonic() >= deadline:
                    raise MongoProbeError("Mongo seed did not reach all three members")
                time.sleep(0.1)
            return self
        except BaseException as exc:
            self._finish(exc, drop=seeded)
            raise

    def _finish(self, original_error, *, drop=True):
        rpc, self._rpc = self._rpc, None
        cleanup_error = None
        try:
            if drop:
                for attempt in range(3):
                    try:
                        rpc.call("drop")
                        break
                    except MongoProbeError:
                        if attempt == 2:
                            cleanup_error = MongoProbeError(
                                f"Could not confirm cleanup of biotrack.{self.collection_name}"
                            )
                        else:
                            time.sleep(0.15)
        finally:
            try:
                rpc.close()
            except (MongoProbeError, OSError, subprocess.SubprocessError):
                if cleanup_error is None:
                    cleanup_error = MongoProbeError("Could not confirm removal of Mongo probe worker")
        if cleanup_error is not None:
            if original_error is None:
                raise cleanup_error
            original_error.add_note(str(cleanup_error))

    def __exit__(self, exc_type, exc, traceback):
        self._finish(exc)

    def _call(self, op, **args):
        rpc = self._rpc
        if rpc is None:
            raise MongoProbeError("Use MongoProbe inside its context manager")
        return rpc.call(op, **args)

    def target(self, scenario: str) -> str:
        """Return the currently healthy primary or a healthy secondary Compose service."""
        if scenario not in ("primary_down", "secondary_down"):
            raise ValueError("Expected primary_down or secondary_down")
        return self._call("target", scenario=scenario)

    def read(self) -> bool:
        """Read the seed via secondaryPreferred; raise if the read cannot be confirmed."""
        return self._call("read")

    def write(self, probe_id: str) -> bool:
        """Insert a unique probe ID with majority acknowledgment, or raise."""
        self._validate_id(probe_id)
        return self._call("write", probe_id=probe_id)

    def verified(self, probe_id: str, stopped_service: str | None = None) -> bool:
        """Check all three directly, including the previously stopped service."""
        self._validate_id(probe_id)
        if stopped_service is not None and stopped_service not in _SERVICES:
            raise ValueError("Expected a Mongo Compose service name")
        return self._call("verified", probe_id=probe_id)

    def ready(self) -> bool:
        """Check all three are healthy replica members and a primary is available."""
        return self._call("ready")

    @staticmethod
    def _validate_id(probe_id):
        if not isinstance(probe_id, str) or not 0 < len(probe_id) <= 256 or probe_id == "seed":
            raise ValueError("Expected a nonempty probe ID string (up to 256 chars, not 'seed')")
