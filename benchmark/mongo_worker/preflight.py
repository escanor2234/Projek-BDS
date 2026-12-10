"""No-disruption local check: python -m benchmark.mongo_worker.preflight."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from benchmark.ha_mongo import MongoProbe, _SERVICES, _docker


def collection_absent(service, collection):
    # Only the bootstrap container has credentials; connect directly from it to each member.
    script = """
        const conn = new Mongo('mongodb://' + MEMBER + ':27017/?directConnection=true'
            + '&readPreference=secondaryPreferred&serverSelectionTimeoutMS=1500');
        if (!conn.getDB('admin').auth(process.env.MONGO_INITDB_ROOT_USERNAME,
                                      process.env.MONGO_INITDB_ROOT_PASSWORD).ok) quit(2);
        const db = conn.getDB('biotrack');
        const deadline = Date.now() + 3000;
        do {
            if (db.getCollectionInfos({name: COLLECTION}).length === 0) quit(0);
            sleep(100);
        } while (Date.now() < deadline);
        quit(3);
    """.replace("MEMBER", json.dumps(service)).replace("COLLECTION", json.dumps(collection))
    _docker([
        "compose", "--env-file", ".env", "-f", "docker-compose.yml",
        "exec", "-T", "mongodb", "mongosh", "--nodb", "--quiet", "--eval", script,
    ])


def main():
    with MongoProbe() as probe:
        assert probe.ready()
        primary = probe.target("primary_down")
        secondary = probe.target("secondary_down")
        assert primary in _SERVICES and secondary in _SERVICES and primary != secondary
        probe_id = uuid4().hex
        assert not probe.verified(probe_id, secondary)

        start = threading.Barrier(2, timeout=2)

        def concurrent(fn, *args):
            start.wait()
            result = fn(*args)
            assert result is True

        with ThreadPoolExecutor(max_workers=2) as pool:
            read = pool.submit(concurrent, probe.read)
            write = pool.submit(concurrent, probe.write, probe_id)
            read.result()
            write.result()

        deadline = time.monotonic() + 5
        while not probe.verified(probe_id, secondary):
            if time.monotonic() >= deadline:
                raise RuntimeError("Probe insert did not reach all three members")
            time.sleep(0.1)
        collection = probe.collection_name

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda service: collection_absent(service, collection), _SERVICES))
    print(f"PASS: primary={primary}, secondary={secondary}; concurrent read/majority write, "
          f"verification and cleanup on all three members ({collection})")


if __name__ == "__main__":
    main()
