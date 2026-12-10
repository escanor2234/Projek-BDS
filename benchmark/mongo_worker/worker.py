"""Stdin/stdout JSON RPC service. No Docker or host access needed."""

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from pymongo import MongoClient, ReadPreference
from pymongo.errors import ConnectionFailure, OperationFailure, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

_TIMEOUT_MS = 1300
_RS = "rs0"
_DB = "biotrack"
_SLOTS = 8
_TRANSIENT = {6, 7, 26, 89, 91, 189, 262, 9001, 10107, 11600, 11602, 13435, 13436}


class CheckFailed(Exception):
    pass


def _available(check):
    try:
        return check()
    except PyMongoError as exc:
        if exc.timeout or isinstance(exc, ConnectionFailure) or (
            isinstance(exc, OperationFailure) and exc.code in _TRANSIENT
        ):
            return False
        raise


class Probe:
    def __init__(self, stack, username, password, collection, services):
        self.addresses = {f"{service}:27017": service for service in services}
        self.collection_name = collection

        def client(hosts, **options):
            return stack.enter_context(MongoClient(
                hosts, username=username, password=password, authSource="admin",
                replicaSet=_RS, timeoutMS=_TIMEOUT_MS,
                serverSelectionTimeoutMS=1000, connectTimeoutMS=700,
                heartbeatFrequencyMS=500, maxPoolSize=_SLOTS, **options,
            ))

        self.reader = client(list(self.addresses), read_preference=ReadPreference.SECONDARY_PREFERRED)
        self.writer = client(list(self.addresses))
        self.direct = {
            host: client(host, directConnection=True, read_preference=ReadPreference.SECONDARY_PREFERRED)
            for host in self.addresses
        }
        self.reads = self.reader[_DB].get_collection(collection, read_concern=ReadConcern("majority"))
        self.writes = self.writer[_DB].get_collection(collection, write_concern=WriteConcern(w="majority"))
        self.checks = stack.enter_context(ThreadPoolExecutor(max_workers=_SLOTS * 4))

    def _roles(self):
        status = self.writer.admin.command("replSetGetStatus")
        members = status["members"]
        if status["set"] != _RS or {m["name"] for m in members} != self.addresses.keys():
            raise CheckFailed
        return {
            self.addresses[m["name"]]: m["stateStr"]
            for m in members if m["health"] == 1
        }

    def target(self, scenario):
        role = {"primary_down": "PRIMARY", "secondary_down": "SECONDARY"}[scenario]
        matches = sorted(service for service, state in self._roles().items() if state == role)
        if not matches:
            raise CheckFailed
        return matches[0]

    def read(self):
        if self.reads.find_one({"_id": "seed"}, {"_id": 1}) is None:
            raise CheckFailed
        return True

    def seed(self):
        return self.write("seed")

    def write(self, probe_id):
        return self.writes.insert_one({"_id": probe_id}).acknowledged

    def verified(self, probe_id):
        def contains(client):
            return client[_DB][self.collection_name].find_one({"_id": probe_id}, {"_id": 1}) is not None

        checks = [self.checks.submit(_available, lambda c=c: contains(c)) for c in self.direct.values()]
        return all([check.result() for check in checks])

    def ready(self):
        def hello_role(client):
            hello = client.admin.command("hello")
            if hello.get("setName") == _RS:
                if hello.get("isWritablePrimary"):
                    return "PRIMARY"
                if hello.get("secondary"):
                    return "SECONDARY"
            return None

        status = self.checks.submit(_available, self._roles)
        checks = {
            self.addresses[host]: self.checks.submit(_available, lambda c=c: hello_role(c))
            for host, c in self.direct.items()
        }
        direct_roles = {service: check.result() for service, check in checks.items()}
        return direct_roles == status.result() and sorted(direct_roles.values()) == [
            "PRIMARY", "SECONDARY", "SECONDARY",
        ]

    def drop(self):
        self.writes.drop()


def main():
    output_lock = threading.Lock()

    def reply(request, **fields):
        with output_lock:
            print(json.dumps({"id": request["id"], **fields}), flush=True)

    with ExitStack() as stack:
        init = sys.stdin.readline()
        if not init:
            return
        request = json.loads(init)
        try:
            if request["op"] != "init":
                raise CheckFailed
            probe = Probe(stack, **request["args"])
        except Exception:
            reply(request, ok=False, error="worker error")
            return
        reply(request, ok=True)
        calls = {name: getattr(probe, name) for name in (
            "seed", "read", "write", "verified", "ready", "target", "drop",
        )}
        slots = threading.BoundedSemaphore(_SLOTS)

        def run(request):
            error = "worker error"
            try:
                result = calls[request["op"]](**request["args"])
            except CheckFailed:
                error = "check failed"
            except PyMongoError as exc:
                error = "timeout" if exc.timeout else (
                    "unavailable" if isinstance(exc, ConnectionFailure) else "database error"
                )
            except Exception:
                pass
            else:
                reply(request, ok=True, result=result)
                return
            finally:
                slots.release()
            reply(request, ok=False, error=error)

        with ThreadPoolExecutor(max_workers=_SLOTS) as operations:
            for line in sys.stdin:
                request = json.loads(line)
                if request["op"] == "shutdown":
                    reply(request, ok=True)
                    break
                if slots.acquire(blocking=False):
                    operations.submit(run, request)
                else:
                    reply(request, ok=False, error="busy")


if __name__ == "__main__":
    main()
