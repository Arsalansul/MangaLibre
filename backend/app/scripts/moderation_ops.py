"""Bounded operational entry points for the moderation queue MCP.

All reads and decisions go through the same admin handlers as the web UI. The
root-owned production wrapper validates the command line before it reaches
this module; the application layer still checks the expected current status
under a row lock before committing a decision.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass

from app.api.admin import ModerationDecisionRequest, moderate_title, moderation_titles
from app.database.session import async_session


@dataclass(frozen=True)
class _Operator:
    id: str = "mangalibre-ops-mcp"


async def _list(args: argparse.Namespace) -> None:
    async with async_session() as db:
        result = await moderation_titles(
            page=args.page,
            page_size=args.limit,
            status=args.status,
            q=args.query,
            current_user=_Operator(),
            db=db,
        )
    print(json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")))


async def _decide(args: argparse.Namespace) -> None:
    async with async_session() as db:
        result = await moderate_title(
            args.title_id,
            ModerationDecisionRequest(
                action=args.action,
                expected_status=args.expected_status,
                content_rating=args.content_rating,
            ),
            current_user=_Operator(),
            db=db,
        )
    print(json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list")
    listing.add_argument("--page", type=int, required=True)
    listing.add_argument("--limit", type=int, required=True)
    listing.add_argument(
        "--status", choices=("all", "quarantined", "blocked", "public"), required=True,
    )
    listing.add_argument("--query", default="")
    listing.set_defaults(run=_list)

    decision = commands.add_parser("decide")
    decision.add_argument("--title-id", type=int, required=True)
    decision.add_argument(
        "--action", choices=("approve", "block", "recheck", "set_rating"), required=True,
    )
    decision.add_argument(
        "--expected-status", choices=("public", "quarantined", "blocked"), required=True,
    )
    decision.add_argument(
        "--content-rating", choices=("safe", "mature", "suggestive", "explicit"),
    )
    decision.set_defaults(run=_decide)
    return root


async def main() -> None:
    args = parser().parse_args()
    if args.command == "list":
        if args.page < 1 or not 1 <= args.limit <= 30:
            raise SystemExit("page must be positive and limit must be between 1 and 30")
        if len(args.query) > 120:
            raise SystemExit("query must contain at most 120 characters")
    elif args.title_id < 1:
        raise SystemExit("title id must be positive")
    if args.command == "decide":
        if args.action == "set_rating" and args.content_rating is None:
            raise SystemExit("set_rating requires content rating")
        if args.action != "set_rating" and args.content_rating is not None:
            raise SystemExit("content rating is accepted only for set_rating")
    await args.run(args)


if __name__ == "__main__":
    asyncio.run(main())
