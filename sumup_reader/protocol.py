"""Wire protocol for SumUp card readers (Air, Solo, Pin+ families).

Everything here is derived from static analysis of the SumUp Business Android
app (com.kaching.merchant 2.195.0).  No SumUp code is included.

Frame layout (before any BLE byte-stuffing)::

    STX | len_hi len_lo | seq | module | command | data... | crc_hi crc_lo | ETX

* ``len`` is the number of bytes from ``module`` through the end of ``data``.
* ``crc`` is CRC-16/XMODEM (poly 0x1021, init 0, no reflection) over
  ``len_hi len_lo seq module command data``.  It is appended big-endian.
* Bit 7 of ``len_hi`` marks a protected (SECPP) message.  The commands in this
  module are all plaintext.
"""

from __future__ import annotations

from dataclasses import dataclass

STX = 0x02
ETX = 0x03

# Reader command module / command pairs seen in the app.
MODULE_READER = 0x01
CMD_GET_DEVICE_INFO = 0x01
CMD_RESULT_DISPLAY = 0x0A
CMD_DISPLAY_TEXT = 0x0B
CMD_SHOW_TEXT_SCREEN = 0x17
CMD_ENTER_TIP = 0x1D
CMD_LAUNCH_TRANSACTION = 0x1F
CMD_LEAVE_PROTECTED_SESSION = 0x02  # with MODULE_PROTECTED = 0x02
CMD_TERMINATE_TRANSACTION = 0x01  # with MODULE_TERMINATE = 0x90
MODULE_PROTECTED = 0x02
MODULE_TERMINATE = 0x90
MODULE_UNSOLICITED = 0x81

# Default tags requested with get_device_info (same list the app uses).
GET_DEVICE_INFO_TAGS = bytes.fromhex(
    "C1C2C3C4C5C6C7C8C9CACBCCCDCECFD0DF1FDF20"
)


def _make_crc_table() -> tuple[int, ...]:
    table = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC_TABLE = _make_crc_table()


def crc16(data: bytes) -> int:
    """CRC-16/XMODEM (the app calls it CRC16)."""
    crc = 0
    for byte in data:
        crc = _CRC_TABLE[((crc >> 8) ^ byte) & 0xFF] ^ ((crc << 8) & 0xFFFF)
    return crc


def frame(module: int, command: int, data: bytes, seq: int) -> bytes:
    """Build a complete plaintext link frame including STX/CRC/ETX."""
    length = 2 + len(data)
    if length > 0x3FFF:
        raise ValueError("payload too large for one frame")
    hi = (length >> 8) & 0x3F
    lo = length & 0xFF
    body = bytes((hi, lo, seq & 0xFF, module & 0xFF, command & 0xFF)) + data
    return bytes((STX,)) + body + crc16(body).to_bytes(2, "big") + bytes((ETX,))


@dataclass(frozen=True)
class Message:
    """A parsed link frame returned by the reader."""

    seq: int
    module: int
    command: int
    data: bytes
    status: int | None
    raw: bytes

    @property
    def unsolicited(self) -> bool:
        return self.module == MODULE_UNSOLICITED

    def hex(self) -> str:
        return self.raw.hex(" ").upper()


def parse_frame(raw: bytes) -> Message:
    """Parse one complete frame. Raises ValueError on malformed input."""
    if len(raw) < 8 or raw[0] != STX or raw[-1] != ETX:
        raise ValueError("not a framed reader message")
    length = ((raw[1] & 0x3F) << 8) | raw[2]
    if len(raw) != length + 7:
        raise ValueError(f"length mismatch: frame says {length}, got {len(raw) - 7}")
    body = raw[1 : 4 + length]
    if crc16(body) != int.from_bytes(raw[4 + length : 6 + length], "big"):
        raise ValueError("CRC mismatch")
    payload = raw[4 : 4 + length]
    status = None
    if len(payload) >= 4:
        status = int.from_bytes(payload[2:4], "big")
    return Message(
        seq=raw[3],
        module=raw[4],
        command=raw[5],
        data=payload[2:],
        status=status,
        raw=raw,
    )


# --- BLE byte-stuffing (Pin+/GMX family only) --------------------------------

_ESCAPED = frozenset((0x08, 0x0A, 0x0C, 0x0D, 0x0E))


def stuff(data: bytes, new_firmware: bool = False) -> bytes:
    """Apply the reader's 0x0E escape codec and append the end marker."""
    out = bytearray()
    for byte in data:
        if byte == 0x00:
            out.append(0x0C)
        elif byte in _ESCAPED:
            out += bytes((0x0E, byte | 0xF0))
        else:
            out.append(byte)
    out += bytes((0x0E, 0x0F if new_firmware else 0x0E))
    return bytes(out)


def unstuff(data: bytes) -> bytes:
    """Inverse of :func:`stuff` (trailing end marker is discarded)."""
    out = bytearray()
    escaped = False
    for byte in data:
        if escaped:
            if byte != 0x0E:
                out.append(byte & 0x0F)
            escaped = False
        elif byte == 0x0C:
            out.append(0)
        elif byte == 0x0E:
            escaped = True
        else:
            out.append(byte)
    return bytes(out)


# --- TLV helpers -------------------------------------------------------------


def ber_len(value: int) -> bytes:
    """BER length encoding used by the reader's TLV commands."""
    if value < 0x80:
        return bytes((value,))
    encoded = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return bytes((0x80 | len(encoded),)) + encoded


def tlv(tag: bytes, value: bytes) -> bytes:
    return tag + ber_len(len(value)) + value


def _y(value: int) -> bytes:
    if not 0 <= value <= 0xFF:
        raise ValueError("y coordinate must fit in one byte")
    return bytes((value,))


# --- Commands ----------------------------------------------------------------


def display_text(text: str, *, seq: int = 1) -> bytes:
    """Build an Air-family ``display_text`` (0x010B) command.

    Payload layout was verified against a public capture of a SumUp Air
    packet ("Please remove card", CRC 0x3C62)::

        00 00 00 01 00 <len+1> <text> 00 FF 08

    ``len+1`` counts the text bytes plus the terminating NUL.  The reader
    displays a single line/message; use :func:`show_text` on Solo readers for
    a multi-line layout.
    """
    raw = text.encode("utf-8")
    if len(raw) + 1 > 0xFF:
        raise ValueError("text is too long for the 0x010B length field")
    data = b"\x00\x00\x00\x01\x00" + bytes((len(raw) + 1,)) + raw + b"\x00\xFF\x08"
    return frame(MODULE_READER, CMD_DISPLAY_TEXT, data, seq)


def show_text(
    lines: list[str] | tuple[str, ...],
    *,
    seq: int = 1,
    centered: bool = False,
    total_label: str = "",
) -> bytes:
    """Build a ``show_text_screen`` (0x0117) command.

    The reader screen is roughly 240px tall and the app lays text out in 48px
    rows.  Up to six lines are rendered; longer input is truncated to six.
    ``total_label`` is drawn at the bottom in place of the app's basket total.
    """
    rows = list(lines)[: 5 if total_label else 6]
    x_align = b"\x00" if centered else b"\x01"
    blocks = bytearray()
    for index, line in enumerate(rows):
        children = (
            tlv(b"\xC0", line.encode("utf-8"))
            + tlv(b"\xC5", x_align)
            + tlv(b"\xC7", b"\x01")
            + tlv(b"\xC6", _y(index * 48))
        )
        blocks += tlv(b"\xE1", bytes(children))
    if total_label:
        children = (
            tlv(b"\xC0", total_label.encode("utf-8"))
            + tlv(b"\xC5", b"\x01")
            + tlv(b"\xC7", b"\x01")
            + tlv(b"\xC6", _y(240))
        )
        blocks += tlv(b"\xE1", bytes(children))
    # Same top-level tags the app sends: screen timeout (0), abort button (0),
    # then the E0 text-block container.
    body = tlv(b"\xC0", b"\x00") + tlv(b"\xC1", b"\x00") + tlv(b"\xE0", bytes(blocks))
    data = len(body).to_bytes(2, "big") + body
    return frame(MODULE_READER, CMD_SHOW_TEXT_SCREEN, data, seq)


def show_result(approved: bool, *, seq: int = 1, timeout_seconds: int = 3) -> bytes:
    """Build a ``result_display`` (0x010A) command.

    ``0xC3`` is the approved icon, ``0xC7`` the declined icon.  This only draws
    on the reader screen; it does not record or settle any payment.
    """
    status = 0xC3 if approved else 0xC7
    data = bytes((status, 0x00, timeout_seconds & 0xFF))
    return frame(MODULE_READER, CMD_RESULT_DISPLAY, data, seq)


def get_device_info(seq: int = 1, tags: bytes = GET_DEVICE_INFO_TAGS) -> bytes:
    return frame(MODULE_READER, CMD_GET_DEVICE_INFO, tags, seq)


def leave_protected_session(seq: int = 1) -> bytes:
    """0x0202 — mirrors the app's "leave protected mode" command."""
    return frame(MODULE_PROTECTED, CMD_LEAVE_PROTECTED_SESSION, b"", seq)


def terminate_transaction(seq: int = 1) -> bytes:
    return frame(MODULE_TERMINATE, CMD_TERMINATE_TRANSACTION, b"", seq)


def launch_transaction(
    amount_cents: int,
    *,
    merchant_info: str = "",
    offline: bool = False,
    random_byte: int = 0x00,
    seq: int = 1,
) -> bytes:
    """Build a ``launch_transaction`` (0x011F) command.

    The app sends this after an ``init_transaction`` payload obtained from
    SumUp's backend.  Without that session the reader may ignore the command or
    time out; it is included for experiments and is documented as such.
    """
    if not 0 <= amount_cents <= 0xFFFFFFFF:
        raise ValueError("amount must fit in an unsigned 32-bit cent value")
    merchant = merchant_info[:20].encode("ascii", "replace")
    amount = amount_cents.to_bytes(4, "big")

    init = tlv(b"\x9F\x4E", merchant) + tlv(b"\x81", amount)
    if offline:
        init += tlv(b"\xE5", tlv(b"\xC4", b"\x00\x00"))
    trx_init = tlv(b"\xF1", init)
    extras = tlv(b"\xF2", tlv(b"\xC1", bytes((random_byte & 0xFF,))))
    body = trx_init + extras

    data = bytes((0x3C, 0x01, 0x04 if offline else 0x05)) + len(body).to_bytes(2, "big") + body
    return frame(MODULE_READER, CMD_LAUNCH_TRANSACTION, data, seq)


def parse_device_info(message: Message) -> dict[int, bytes]:
    """Extract the TLV map from a get_device_info response."""
    if message.module != MODULE_READER or message.command != CMD_GET_DEVICE_INFO:
        raise ValueError("not a get_device_info response")
    payload = message.data
    # The response payload is: module, command, status(2), then TLVs.
    tlvs = payload[2:] if len(payload) > 2 else b""
    result: dict[int, bytes] = {}
    index = 0
    while index < len(tlvs):
        tag = tlvs[index]
        index += 1
        if index >= len(tlvs):
            break
        first = tlvs[index]
        index += 1
        if first & 0x80:
            count = first & 0x0F
            length = int.from_bytes(tlvs[index : index + count], "big")
            index += count
        else:
            length = first
        value = tlvs[index : index + length]
        index += length
        result[tag] = value
    return result


def describe_device_info(info: dict[int, bytes]) -> str:
    """Human-readable summary of a get_device_info response."""
    def number(tag: int) -> str:
        value = info.get(tag, b"")
        return str(int.from_bytes(value, "big")) if value else "?"

    def dotted(tag: int) -> str:
        value = info.get(tag, b"")
        value = value.lstrip(b"\x00") or b"\x00"
        return ".".join(str(byte) for byte in value)

    def printable(tag: int) -> str:
        value = info.get(tag, b"")
        return "".join(chr(byte) for byte in value if 32 <= byte < 127).strip()

    def serial(tag: int) -> str:
        value = info.get(tag, b"")
        return f"{int.from_bytes(value, 'big') >> 2:012d}" if value else "?"

    parts = [
        f"svpp={dotted(0xC1)}",
        f"base_fw={number(0xCE)}",
        f"bt_fw={number(0xD0)}",
        f"part={printable(0xC6)}",
        f"serial={serial(0xC7)}",
        f"display={printable(0xC8)}",
        f"battery={number(0xCC)}%",
    ]
    return ", ".join(parts)
