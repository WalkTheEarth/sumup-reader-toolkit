"""Bluetooth LE client for SumUp card readers (display commands only)."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import Iterable

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from . import protocol as proto

CHUNK_SIZE = 20  # safe for the default 23-byte ATT MTU; the app uses 244 when MTU=247
AIR_TEXT_MAX_BYTES = 19  # observed: 19 bytes OK, 23 bytes -> 0xFFF6 NO_SPACE_LCD

AIR_SERVICES = {
    # Air / Air Lite / Air Pin / Air v3 / Air v4 / 3G (BP55)
    "d839fc3c-84dd-4c36-9126-187b07255125": "SumUp 3G",
    "d839fc3c-84dd-4c36-9126-187b07255126": "Air Lite",
    "d839fc3c-84dd-4c36-9126-187b07255127": "Air Pin",
    "d839fc3c-84dd-4c36-9126-187b07255128": "Air Lite v2",
    "d839fc3c-84dd-4c36-9126-187b07255129": "Air v3",
    "d839fc3c-84dd-4c36-9126-187b07255130": "Air v4",
    "134441a1-384e-4100-9c1d-d0cff27c5a60": "Solo",
    "2d9d68c9-52fa-407b-8a8f-ca406ac390b7": "Solo UL",
}

# GMX family (Pin+ / Pin+ Lite / Pin+ CLess).  Two different GATT layouts.
PINPLUS_SINGLE_SERVICES = {
    "bc2f4cc6-aaef-4351-9034-d66268e328f0": "Pin+",
    "bc2f4cc6-aaef-4351-9034-d66268e328f1": "Pin+ Wuble",
}
PINPLUS_SERVICES = {
    "e3bbc0ac-6ab5-4d40-a86c-f6ab146c9b4b": "Pin+ CSR",
    "e3bbc0ac-6ab5-4d40-a86c-f6ab146c9b4c": "Pin+ CSR (wake fix)",
    "11a7a236-d841-42d1-a99c-061c6e909bf9": "Pin+ Lite",
    "11a7a236-d841-42d1-a99c-061c6e909bfa": "Pin+ Lite v2",
    "11a7a236-d841-42d1-a99c-061c6e909bfb": "Pin+ CLess",
}

# Air-family GATT characteristics.
AIR_WRITE = "b378db85-4ec3-4daa-828e-1b99607bd6a0"
AIR_READ = "1f6b14c9-97fa-4f1e-aaa6-7e152fdd04f4"
AIR_STATUS = "22ffc547-1bef-48e2-aa87-b87e23ac0bbd"
AIR_WAKE = "f953144b-e33a-4079-b202-e3d7c1f3dbb0"

# GMX Pin+ characteristics.
GMX_DATA = "d1f4c2d0-f8c2-4565-9349-e0312effd1ee"
GMX_STATUS = "d329a8cb-b872-4c13-971b-72bca85ef0cd"
GMX_WAKE = "4e6efab4-7028-49d4-8458-95e69a93607d"
GMX_SINGLE_DATA = "06d1e5e7-79ad-4a71-8faa-373789f7d93c"

DEVICE_NAME_CHAR = "00002a00-0000-1000-8000-00805f9b34fb"


class SumUpReaderError(RuntimeError):
    pass


@dataclass(frozen=True)
class FoundReader:
    name: str
    address: str
    rssi: int
    service_uuid: str
    model: str
    device: BLEDevice


def classify(service_uuids: Iterable[str]) -> tuple[str, str] | None:
    """Return (family, service_uuid) for the first SumUp service found."""
    for uuid in service_uuids:
        uuid = uuid.lower()
        if uuid in AIR_SERVICES:
            return "air", uuid
        if uuid in PINPLUS_SERVICES:
            return "pinplus", uuid
        if uuid in PINPLUS_SINGLE_SERVICES:
            return "pinplus-single", uuid
    return None


async def scan(timeout: float = 8.0, include_unknown: bool = False) -> list[FoundReader]:
    """Scan for SumUp readers by advertised service UUID."""
    found: dict[str, FoundReader] = {}

    def on_detection(device: BLEDevice, adv: AdvertisementData) -> None:
        family = classify(adv.service_uuids)
        if family is None and not include_unknown:
            return
        service_uuid = family[1] if family else ""
        model = (family[1] if family else "")
        if family:
            table = AIR_SERVICES if family[0] == "air" else (
                PINPLUS_SERVICES if family[0] == "pinplus" else PINPLUS_SINGLE_SERVICES
            )
            model = table[service_uuid]
        name = adv.local_name or device.name or ""
        found[device.address] = FoundReader(
            name=name,
            address=device.address,
            rssi=adv.rssi,
            service_uuid=service_uuid,
            model=model or "unknown",
            device=device,
        )

    scanner = BleakScanner(detection_callback=on_detection)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()
    return sorted(found.values(), key=lambda reader: -reader.rssi)


class SumUpReader:
    """Connect to one reader and send display-only commands.

    Example::

        reader = await SumUpReader.connect(device)
        await reader.display_text(["Hello", "from Python"])
        await reader.disconnect()
    """

    def __init__(self, client: BleakClient, family: str, service_uuid: str) -> None:
        self.client = client
        self.family = family
        self.service_uuid = service_uuid
        self.seq = 1
        self._queue: asyncio.Queue[proto.Message] = asyncio.Queue()
        self._status_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._characteristics: dict[str, object] = {}
        self._buffer = bytearray()
        self._write_char = ""
        self._data_char = ""
        self._new_firmware = False
        self.name = ""
        self._pair = True
        self._pair_error: Exception | None = None
        self._just_paired = False
        self.device_info_data: dict[int, bytes] | None = None

    # -- connection ---------------------------------------------------------

    @classmethod
    async def connect(
        cls,
        target: BLEDevice | str,
        *,
        timeout: float = 20.0,
        device_name: str | None = None,
        pair: bool = True,
    ) -> "SumUpReader":
        client = BleakClient(target, timeout=timeout)
        try:
            await client.connect()
        except Exception as exc:  # bleak raises several types
            raise SumUpReaderError(
                f"could not connect to {target}: {exc}. If the reader needs bonding, "
                "run `bluetoothctl pair <ADDRESS>` first."
            ) from exc

        name = device_name or getattr(target, "name", None) or ""
        if not name:
            with contextlib.suppress(Exception):
                value = await client.read_gatt_char(DEVICE_NAME_CHAR)
                name = value.decode("utf-8", "replace").strip("\x00 ")
        if not name:
            with contextlib.suppress(Exception):
                name = client.address  # last resort; wake will likely fail

        reader = cls(client, "", "")
        reader.name = name
        reader._pair = pair
        try:
            await reader._set_up()
            await reader._handshake()
        except Exception:
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise
        return reader

    def _characteristic(self, uuid: str):
        return self._characteristics.get(uuid.lower())

    async def _set_up(self) -> None:
        self._characteristics = {
            characteristic.uuid.lower(): characteristic
            for service in self.client.services
            for characteristic in service.characteristics
        }
        services = [service.uuid.lower() for service in self.client.services]
        for uuid in services:
            if uuid in AIR_SERVICES:
                self.family = "air"
                break
            if uuid in PINPLUS_SERVICES:
                self.family = "pinplus"
                break
            if uuid in PINPLUS_SINGLE_SERVICES:
                self.family = "pinplus-single"
                break
        else:
            raise SumUpReaderError(
                "no known SumUp reader service found; discovered: " + ", ".join(services)
            )
        self.service_uuid = uuid

        if self.family == "air":
            self._write_char, self._data_char = AIR_WRITE, AIR_READ
        elif self.family == "pinplus":
            self._write_char = self._data_char = GMX_DATA
        else:
            self._write_char = self._data_char = GMX_SINGLE_DATA

        missing = [
            role
            for role, uuid in (
                ("write", self._write_char),
                ("data notify", self._data_char),
            )
            if self._characteristic(uuid) is None
        ]
        if missing:
            raise SumUpReaderError(
                f"reader service {self.service_uuid} is missing characteristic(s): "
                + ", ".join(missing)
            )

        await self.client.start_notify(self._data_char, self._on_data)
        if False:
            pass

        if self.family == "air":
            status = self._characteristic(AIR_STATUS)
            wake = self._characteristic(AIR_WAKE)
        elif self.family == "pinplus":
            status = self._characteristic(GMX_STATUS)
            wake = self._characteristic(GMX_WAKE)
        else:
            status = wake = None

        if status is not None:
            await self.client.start_notify(status.uuid, self._on_status)
        self._status_char = status.uuid if status is not None else ""
        self._wake_char = wake.uuid if wake is not None else ""

    async def _handshake(self) -> None:
        if self.family == "pinplus-single":
            await self.client.start_notify(self._data_char, self._on_data)
            await asyncio.sleep(0.3)
            await self._initialize()
            return
        if not self._status_char:
            await self.client.start_notify(self._data_char, self._on_data)
            await self._initialize()
            return

        status = await self._read_status()
        if status is None:
            status = await self._wait_status(timeout=5.0)
        if status in (0x30, 0x33):  # asleep: send the name-derived wake code
            await self._write(self._wake_char, self._wake_payload())
            status = await self._poll_status((0x31, 0x34), timeout=8.0)
        if status == 0x31:  # awake and asking for a bond
            await self._ensure_paired()
        elif status == 0x34:  # awake and already ready; the app skips bonding here
            pass
        elif status is None:
            # Stay quiet readers are tolerated; the info command will tell us
            # whether writes are actually accepted.
            pass
        else:
            raise SumUpReaderError(
                f"unexpected reader status 0x{status:02X}; expected 0x31/0x34 after wake"
            )

        await self.client.start_notify(self._data_char, self._on_data)
        await asyncio.sleep(0.8 if self._just_paired else 0.3)
        await self._initialize()

    async def _initialize(self) -> None:
        try:
            info = await self.device_info(timeout=4.0)
        except SumUpReaderError:
            if self._pair_error is not None:
                raise SumUpReaderError(self._pair_reset_message()) from self._pair_error
            raise
        self.device_info_data = info

    def _pair_reset_message(self) -> str:
        return (
            "the reader requires Bluetooth pairing but rejected this host "
            f"({self._pair_error}). Reset the reader's Bluetooth: unplug it, switch it "
            "off, hold the power button until the screen shows 'Release...', release it, "
            "and wait for the beep. Then reconnect."
        )

    async def _ensure_paired(self) -> None:
        if not self._pair:
            return
        try:
            await self.client.pair()
            self._just_paired = True
        except Exception as exc:  # noqa: BLE001 - backend-specific error types
            message = str(exc)
            if "AlreadyExists" in message or "already" in message.lower():
                return
            self._pair_error = exc

    async def _read_status(self) -> int | None:
        if not self._status_char:
            return None
        try:
            value = await self.client.read_gatt_char(self._status_char)
        except Exception:
            return None
        return value[0] if value else None

    async def _poll_status(self, wanted: tuple[int, ...], timeout: float) -> int | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        status = None
        while loop.time() < deadline:
            status = await self._read_status()
            if status in wanted:
                return status
            await asyncio.sleep(0.4)
        return status

    def _wake_payload(self) -> bytes:
        raw = self.name.encode("utf-8")
        if self.family == "pinplus":
            return proto.crc16(raw).to_bytes(2, "little")
        return raw

    async def _wait_status(self, timeout: float) -> int | None:
        """Wait for the first byte of a status notification."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                value = await asyncio.wait_for(self._status_queue.get(), remaining)
            except asyncio.TimeoutError:
                return None
            if value:
                return value[0]

    # -- notifications -------------------------------------------------------

    def _on_status(self, _sender, data: bytearray) -> None:
        self._status_queue.put_nowait(bytes(data))

    def _on_data(self, _sender, data: bytearray) -> None:
        self._buffer += data
        self._drain()

    def _drain(self) -> None:
        if self.family == "air":
            while len(self._buffer) >= 3:
                length = ((self._buffer[1] & 0x3F) << 8) | self._buffer[2]
                total = length + 7
                if len(self._buffer) < total:
                    return
                raw = bytes(self._buffer[:total])
                del self._buffer[:total]
                self._emit(raw)
        else:
            while True:
                end = self._buffer.find(b"\x0E\x0E")
                if end < 0:
                    return
                raw = proto.unstuff(bytes(self._buffer[: end + 2]))
                del self._buffer[: end + 2]
                self._emit(raw)

    def _emit(self, raw: bytes) -> None:
        try:
            message = proto.parse_frame(raw)
        except ValueError:
            return
        if not message.unsolicited:
            self._queue.put_nowait(message)

    # -- I/O -----------------------------------------------------------------

    async def _write(self, uuid: str, data: bytes) -> None:
        try:
            await self.client.write_gatt_char(uuid, data, response=True)
        except Exception as exc:
            if self._pair_error is not None:
                raise SumUpReaderError(self._pair_reset_message()) from exc
            raise SumUpReaderError(
                f"write to {uuid} failed: {exc}. This usually means the reader is not "
                "bonded; run `bluetoothctl pair <ADDRESS>` first, or reset the reader's "
                "Bluetooth (unplug, hold power until 'Release...', release, wait for beep)."
            ) from exc

    async def send(self, command: bytes, *, timeout: float = 8.0) -> proto.Message | None:
        """Send one framed command and return the reader's reply.

        The reader first sends a generic ``0x8001`` acknowledgement and then,
        for commands that answer, a module/command-specific frame.  Both carry
        the command sequence byte.  We prefer the specific reply and fall back
        to the acknowledgement after a short grace period.
        """
        self._queue = asyncio.Queue()
        payload = proto.stuff(command, self._new_firmware) if self.family != "air" else command
        for offset in range(0, len(payload), CHUNK_SIZE):
            await self._write(self._write_char, payload[offset : offset + CHUNK_SIZE])

        seq, module, kind = command[3], command[4], command[5]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        ack: proto.Message | None = None
        while True:
            wait = deadline - loop.time()
            if ack is not None:
                wait = min(wait, 1.0)  # specific replies normally follow immediately
            if wait <= 0:
                return ack
            try:
                message = await asyncio.wait_for(self._queue.get(), wait)
            except asyncio.TimeoutError:
                return ack
            if message.seq != seq:
                continue
            if message.module == 0x80:
                ack = message
                continue
            if message.module == module and message.command == kind:
                return message
            # Anything else is a status/error frame; keep waiting for the real reply.

    def _next_seq(self) -> int:
        seq = self.seq
        self.seq = (self.seq + 1) & 0xFF
        return seq

    # -- high-level commands -------------------------------------------------

    async def display_text(
        self,
        lines: list[str] | tuple[str, ...],
        *,
        total_label: str = "",
        centered: bool = False,
        live_cart: bool = False,
        timeout: float = 10.0,
    ) -> proto.Message | None:
        """Show text on the reader.

        By default this uses the Air-family ``display_text`` command (0x010B),
        whose packet layout is confirmed by a public hardware capture.  Pass
        ``live_cart=True`` for the Solo-only ``show_text_screen`` (0x0117)
        layout with multiple rows.
        """
        seq = self._next_seq()
        if live_cart:
            return await self.send(
                proto.show_text(lines, seq=seq, total_label=total_label, centered=centered),
                timeout=timeout,
            )
        text = " ".join(line.strip() for line in lines if line.strip())
        raw = text.encode("utf-8")
        if not live_cart and len(raw) > AIR_TEXT_MAX_BYTES:
            raise SumUpReaderError(
                f"text is {len(raw)} bytes; the Air display accepts about "
                f"{AIR_TEXT_MAX_BYTES} bytes before returning 0xFFF6 (NO_SPACE_LCD)"
            )
        return await self.send(proto.display_text(text, seq=seq), timeout=timeout)

    async def show_result(
        self,
        approved: bool,
        *,
        leave_protected_first: bool = False,
        timeout: float = 5.0,
        display_seconds: int = 3,
    ) -> proto.Message | None:
        if leave_protected_first:
            await self.send(proto.leave_protected_session(self._next_seq()), timeout=3.0)
        return await self.send(
            proto.show_result(approved, seq=self._next_seq(), timeout_seconds=display_seconds),
            timeout=timeout,
        )

    async def device_info(self, *, timeout: float = 8.0) -> dict[int, bytes] | None:
        reply = await self.send(proto.get_device_info(self._next_seq()), timeout=timeout)
        if reply is None:
            return None
        if reply.module == 0x80:
            return None  # only the generic acknowledgement arrived
        if reply.module != proto.MODULE_READER or reply.command != proto.CMD_GET_DEVICE_INFO:
            raise SumUpReaderError(
                f"unexpected reply to get_device_info: {reply.hex()} "
                f"(module=0x{reply.module:02X}, command=0x{reply.command:02X})"
            )
        return proto.parse_device_info(reply)

    async def launch_transaction(
        self,
        amount_cents: int,
        *,
        merchant_info: str = "",
        offline: bool = False,
        timeout: float = 10.0,
    ) -> proto.Message | None:
        """Experimental: ask the reader to show a transaction amount screen."""
        return await self.send(
            proto.launch_transaction(
                amount_cents,
                merchant_info=merchant_info,
                offline=offline,
                seq=self._next_seq(),
            ),
            timeout=timeout,
        )

    async def terminate_transaction(self, *, timeout: float = 5.0) -> proto.Message | None:
        return await self.send(proto.terminate_transaction(self._next_seq()), timeout=timeout)

    async def demo_payment(
        self,
        amount_cents: int,
        *,
        currency: str = "EUR",
        hold_seconds: float = 2.0,
        approved: bool = True,
    ) -> None:
        """Purely visual demo: amount screen, short pause, result screen.

        No payment is created, authorised or recorded.  Only use this on a reader
        you own and never to convince anyone that money changed hands.
        """
        amount = f"{amount_cents / 100:.2f} {currency}"
        await self.display_text([f"DEMO {amount} - NOT A PAYMENT"])
        await asyncio.sleep(hold_seconds)
        await self.show_result(approved)

    async def simulate_payment(
        self,
        amount_text: str = "£5",
        *,
        hold_seconds: float = 3.0,
        approved: bool = True,
    ) -> None:
        """Draw the realistic tap/insert prompt, pause, then the result icon.

        Still purely visual: no transaction exists and no money moves.  Keep
        ``amount_text`` short; the Air display rejects prompts over ~19 bytes
        with 0xFFF6 (NO_SPACE_LCD).  Never use this to mislead anyone.
        """
        text = f"TAP OR INSERT {amount_text}"
        await self.display_text([text])
        await asyncio.sleep(hold_seconds)
        await self.show_result(approved, display_seconds=10)

    async def disconnect(self) -> None:
        with contextlib.suppress(Exception):
            await self.client.disconnect()
