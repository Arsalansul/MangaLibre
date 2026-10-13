"""Bounded operational entry points for the ambiguity queue MCP.

The root-owned production wrapper supplies every argument. This module keeps
the actual catalogue decisions inside the same validated application paths as
the admin page instead of duplicating them in shell or SQL.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass

from fastapi import BackgroundTasks
from sqlalchemy import select

from app.api.admin import (
    AmbiguousBulkRequest,
    MergeAndLinkRequest,
    list_ambiguous_mwx,
    merge_duplicates_and_link,
    resolve_ambiguous_mwx_group,
)
from app.database.session import async_session
from app.models.models import MwxCatalogCandidate


@dataclass(frozen=True)
class _Operator:
    id: str = "mangalibre-ops-mcp"


def _candidate_ids(value: str) -> list[int]:
    try:
        values = [int(item) for item in value.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("candidate ids must be integers") from exc
    if not values or len(values) > 50 or any(value < 1 for value in values):
        raise argparse.ArgumentTypeError("provide between 1 and 50 positive candidate ids")
    if len(values) != len(set(values)):
        raise argparse.ArgumentTypeError("candidate ids must be unique")
    return values


async def _assert_one_group(db, candidate_ids: list[int]) -> None:
    rows = (await db.execute(select(
        MwxCatalogCandidate.id, MwxCatalogCandidate.group_key,
    ).where(
        MwxCatalogCandidate.id.in_(candidate_ids),
        MwxCatalogCandidate.state == "ambiguous",
    ))).all()
    if len(rows) != len(candidate_ids):
        raise LookupError("one or more candidates are missing or no longer ambiguous")
    keys = {group_key or f"row-{candidate_id}" for candidate_id, group_key in rows}
    if len(keys) != 1:
        raise ValueError("candidate ids do not belong to one ambiguous group")


async def _list(args) -> None:
    async with async_session() as db:
        result = await list_ambiguous_mwx(
            page=args.page,
            limit=args.limit,
            source=args.source or None,
            current_user=_Operator(),
            db=db,
        )
    print(json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")))


async def _resolve(args) -> None:
    async with async_session() as db:
        await _assert_one_group(db, args.candidate_ids)
        background = BackgroundTasks()
        result = await resolve_ambiguous_mwx_group(
            AmbiguousBulkRequest(
                action=args.action,
                candidate_ids=args.candidate_ids,
                title_id=args.title_id,
            ),
            background,
            current_user=_Operator(),
            db=db,
        )
        await background()
    print(json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")))


async def _merge_link(args) -> None:
    async with async_session() as db:
        await _assert_one_group(db, args.candidate_ids)
        background = BackgroundTasks()
        result = await merge_duplicates_and_link(
            MergeAndLinkRequest(
                keep_id=args.keep_id,
                drop_id=args.drop_id,
                candidate_ids=args.candidate_ids,
            ),
            background,
            current_user=_Operator(),
            db=db,
        )
        await background()
    print(json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list")
    listing.add_argument("--page", type=int, required=True)
    listing.add_argument("--limit", type=int, required=True)
    listing.add_argument("--source", default="")
    listing.set_defaults(run=_list)

    resolve = commands.add_parser("resolve")
    resolve.add_argument("--candidate-ids", type=_candidate_ids, required=True)
    resolve.add_argument("--action", choices=("link", "create", "skip"), required=True)
    resolve.add_argument("--title-id", type=int)
    resolve.set_defaults(run=_resolve)

    merge = commands.add_parser("merge-link")
    merge.add_argument("--candidate-ids", type=_candidate_ids, required=True)
    merge.add_argument("--keep-id", type=int, required=True)
    merge.add_argument("--drop-id", type=int, required=True)
    merge.set_defaults(run=_merge_link)
    return root


async def main() -> None:
    args = parser().parse_args()
    if args.command == "list":
        if args.page < 1 or not 1 <= args.limit <= 25:
            raise SystemExit("page must be positive and limit must be between 1 and 25")
    if args.command == "resolve":
        if args.action == "link" and (args.title_id is None or args.title_id < 1):
            raise SystemExit("link requires a positive title id")
        if args.action != "link" and args.title_id is not None:
            raise SystemExit("title id is accepted only for link")
    if args.command == "merge-link":
        if args.keep_id < 1 or args.drop_id < 1 or args.keep_id == args.drop_id:
            raise SystemExit("keep and drop ids must be different positive integers")
    await args.run(args)


if __name__ == "__main__":
    asyncio.run(main())
