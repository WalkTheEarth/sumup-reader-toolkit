"""Command line interface: ``python -m sumup_reader`` or ``sumup-reader``."""

from __future__ import annotations

import argparse
import asyncio
import sys

from . import protocol as proto
from .client import FoundReader, SumUpReader, SumUpReaderError, scan


def _print_readers(readers: list[FoundReader]) -> None:
    if not readers:
        print("No SumUp readers found.", file=sys.stderr)
        return
    print(f"{'#':<3} {'RSSI':>5}  {'MODEL':<16} {'NAME':<32} ADDRESS", file=sys.stderr)
    for index, reader in enumerate(readers):
        print(
            f"{index:<3} {reader.rssi:>5}  {reader.model:<16} "
            f"{reader.name or '?':<32} {reader.address}",
            file=sys.stderr,
        )


async def _pick(args) -> FoundReader | None:
    if args.address:
        readers = await scan(timeout=min(args.timeout, 3.0))
        for reader in readers:
            if reader.address.lower() == args.address.lower():
                return reader
        # Not advertising right now: still allow connecting by address.
        return FoundReader("", args.address, 0, "", "unknown", None)  # type: ignore[arg-type]
    readers = await scan(timeout=args.timeout)
    if not readers:
        _print_readers(readers)
        return None
    if args.index is not None:
        try:
            return readers[args.index]
        except IndexError:
            print(f"index {args.index} out of range", file=sys.stderr)
            return None
    if len(readers) > 1:
        _print_readers(readers)
        print("Multiple readers found; pick one with --index N or --address MAC.", file=sys.stderr)
        return None
    return readers[0]


async def _run(args) -> int:
    if args.command == "scan":
        readers = await scan(timeout=args.timeout, include_unknown=args.all)
        _print_readers(readers)
        return 0 if readers else 1

    chosen = await _pick(args)
    if chosen is None:
        return 1

    try:
        reader = await SumUpReader.connect(
            chosen.device or chosen.address, device_name=chosen.name or None
        )
    except SumUpReaderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        print(
            f"connected: {reader.name or '?'} ({chosen.address}) "
            f"family={reader.family} service={reader.service_uuid}",
            file=sys.stderr,
        )
        try:
            return await _execute(args, reader)
        except SumUpReaderError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    finally:
        await reader.disconnect()


async def _execute(args, reader: SumUpReader) -> int:
    reply = None
    if args.command == "text":
        reply = await reader.display_text(
            args.lines,
            total_label=args.total_label,
            centered=args.center,
            live_cart=args.live_cart,
        )
        if args.hold > 0:
            print(f"holding connection for {args.hold:g}s", file=sys.stderr)
            await asyncio.sleep(args.hold)
    elif args.command == "result":
        reply = await reader.show_result(not args.declined, leave_protected_first=args.leave_first)
        if args.hold > 0:
            await asyncio.sleep(args.hold)
    elif args.command == "demo":
        await reader.demo_payment(
            args.amount_cents, currency=args.currency, hold_seconds=args.hold_seconds
        )
        if args.hold > 0:
            await asyncio.sleep(args.hold)
    elif args.command == "simulate":
        await reader.simulate_payment(
            args.amount_text, hold_seconds=args.hold_seconds, approved=not args.declined
        )
        if args.hold > 0:
            await asyncio.sleep(args.hold)
    elif args.command == "info":
        info = await reader.device_info()
        if info is None:
            print("no device-info reply (the reader may still be waking up)", file=sys.stderr)
            return 2
        print(proto.describe_device_info(info))
        if args.debug:
            for tag, value in sorted(info.items()):
                print(f"  {tag:02X}: {value.hex(' ').upper()}")
    elif args.command == "launch":
        reply = await reader.launch_transaction(
            args.amount_cents, merchant_info=args.merchant, offline=args.offline
        )
    elif args.command == "terminate":
        reply = await reader.terminate_transaction()

    if args.debug and reply is not None:
        print(f"reply: {reply.hex()}", file=sys.stderr)
    elif reply is None and args.command in ("text", "result", "launch", "terminate"):
        print(
            "warning: no reply from reader (command may still have been displayed)",
            file=sys.stderr,
        )
    return 0


def _amount(text: str) -> int:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("amount must be a number, e.g. 12.34") from exc
    if value < 0:
        raise argparse.ArgumentTypeError("amount must be positive")
    return int(round(value * 100))


def _add_common(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    default = argparse.SUPPRESS if suppress else 8.0
    parser.add_argument("--timeout", type=float, default=default, help="scan timeout in seconds")
    parser.add_argument("--address", default=argparse.SUPPRESS, help="reader Bluetooth address")
    parser.add_argument("--index", type=int, default=argparse.SUPPRESS, help="index from scan list")
    parser.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help="print raw replies")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sumup-reader",
        description="Display text on a SumUp card reader you own. Never takes payments.",
    )
    _add_common(parser)
    parser.set_defaults(address=None, index=None, debug=False)
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="list nearby SumUp readers")
    _add_common(p_scan, suppress=True)
    p_scan.add_argument("--all", action="store_true", help="include non-SumUp BLE devices")

    p_text = sub.add_parser("text", help="show text on the reader screen")
    _add_common(p_text, suppress=True)
    p_text.add_argument("lines", nargs="+", help="one or more lines (max 6)")
    p_text.add_argument("--total-label", default="", help="bottom-line label (LiveCart only)")
    p_text.add_argument("--center", action="store_true", help="center each line (LiveCart only)")
    p_text.add_argument("--live-cart", action="store_true", help="use Solo-only 0x0117 layout")
    p_text.add_argument("--hold", type=float, default=10.0, help="seconds to stay connected")

    p_result = sub.add_parser("result", help="show the approved/declined result screen")
    _add_common(p_result, suppress=True)
    p_result.add_argument("--declined", action="store_true")
    p_result.add_argument("--leave-first", action="store_true", help="leave protected session first")
    p_result.add_argument("--hold", type=float, default=10.0, help="seconds to stay connected")

    p_demo = sub.add_parser("demo", help="visual payment demo (no money moves)")
    _add_common(p_demo, suppress=True)
    p_demo.add_argument("--amount", type=_amount, required=True, help="amount in EUR, e.g. 12.34")
    p_demo.add_argument("--currency", default="EUR")
    p_demo.add_argument("--hold-seconds", type=float, default=2.0)
    p_demo.add_argument("--hold", type=float, default=5.0, help="seconds to stay after the result")

    p_sim = sub.add_parser(
        "simulate", help="draw a tap/insert prompt, then the approved/declined icon"
    )
    _add_common(p_sim, suppress=True)
    p_sim.add_argument(
        "--amount-text",
        default="£5",
        help="short prompt text after 'TAP OR INSERT' (max ~19 bytes)",
    )
    p_sim.add_argument("--hold-seconds", type=float, default=3.0)
    p_sim.add_argument("--declined", action="store_true")
    p_sim.add_argument("--hold", type=float, default=5.0, help="seconds to stay after the result")

    p_info = sub.add_parser("info", help="read firmware/device information")
    _add_common(p_info, suppress=True)

    p_launch = sub.add_parser("launch", help="experimental: ask reader to show an amount")
    _add_common(p_launch, suppress=True)
    p_launch.add_argument("--amount", type=_amount, required=True)
    p_launch.add_argument("--merchant", default="")
    p_launch.add_argument("--offline", action="store_true")

    p_term = sub.add_parser("terminate", help="terminate a transaction / leave the payment flow")
    _add_common(p_term, suppress=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if hasattr(args, "amount") and args.amount is not None:
        args.amount_cents = args.amount
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
