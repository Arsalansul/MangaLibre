"""Resume a sequential genre repair with durable checkpoints and stop guards."""
import argparse
import asyncio
from collections import deque
import fcntl
import json
from pathlib import Path

import httpx

from app.database.session import async_session
from app.services.chapter_providers import chapter_provider_registry
from app.services.genre_repair import SOURCES, candidates, restore


def save(path, state):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


async def fetch_rows(source, cursor, limit):
    async with async_session() as db:
        return await candidates(db, source, cursor, limit)


async def process_one(source, row, write):
    mid, tid, url = row
    snapshot = (await chapter_provider_registry.get(source).catalog_metadata(url)).snapshot
    async with async_session() as db:
        result = await restore(db, mid, source, url, snapshot)
        if result.get("public_after") is False:
            await db.rollback()
            return {"status": "visibility_stop", "added": 0}
        if write:
            await db.commit()
        else:
            await db.rollback()
        return result


async def run(args):
    path = Path(args.state)
    path.parent.mkdir(parents=True, exist_ok=True)
    # One writer per checkpoint, including across detached container invocations.
    with path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sources = list(SOURCES) if args.source == "all" else [args.source]
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
            "version": 1, "sources": sources, "write": args.write,
            "cursors": {}, "completed": [], "errors": [], "processed": 0, "added": 0,
        }
        if state["version"] != 1 or state["sources"] != sources or state["write"] != args.write:
            raise ValueError("Checkpoint source/mode mismatch; use a different state file")
        state.pop("stopped", None)
        save(path, state)
        for source in sources:
            if source in state["completed"]:
                continue
            recent = deque(maxlen=20)
            consecutive = 0
            while True:
                rows = await fetch_rows(source, state["cursors"].get(source, 0), args.batch_size)
                if not rows:
                    state["completed"].append(source)
                    save(path, state)
                    break
                for row in rows:
                    mid, tid, _ = row
                    event = {"source": source, "mapping_id": mid, "title_id": tid}
                    try:
                        result = await process_one(source, row, args.write)
                    except Exception as exc:
                        result = {"status": "error", "error_type": type(exc).__name__}
                        if isinstance(exc, httpx.HTTPStatusError):
                            result["http_status"] = exc.response.status_code
                    event.update(result)
                    failed = result["status"] == "error"
                    # Missing individual pages are recorded for later mapping
                    # review; they do not establish an outage of the source.
                    outage = failed and result.get("http_status") not in {404, 410}
                    recent.append(outage)
                    consecutive = consecutive + 1 if outage else 0
                    stop = (result["status"] == "visibility_stop"
                            or result.get("http_status") == 429
                            or consecutive >= 5
                            or (len(recent) == 20 and sum(recent) >= 10))
                    if failed or result["status"] == "visibility_stop":
                        state["errors"].append(event)
                    if stop:
                        # Do not advance past the triggering title: resume retries it.
                        state["stopped"] = event
                        save(path, state)
                        print(json.dumps({**event, "stopped": True}), flush=True)
                        return 2
                    state["cursors"][source] = mid
                    state["processed"] += 1
                    state["added"] += result.get("added", 0)
                    save(path, state)
                    print(json.dumps({**event, "write": args.write}), flush=True)
                    await asyncio.sleep(args.delay)
        print(json.dumps({"complete": True, "processed": state["processed"],
                          "added": state["added"], "errors": len(state["errors"]),
                          "write": args.write}), flush=True)
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["all", *SOURCES], default="all")
    parser.add_argument("--state", required=True)
    parser.add_argument("--batch-size", type=int, choices=range(1, 501), default=100, metavar="1..500")
    parser.add_argument("--delay", type=float, default=1)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.delay < 1:
        parser.error("--delay must be at least one second")
    raise SystemExit(asyncio.run(run(args)))
