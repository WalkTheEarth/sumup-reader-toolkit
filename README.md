# SumUp Reader Toolkit (Python)

Unofficial, display-only control of SumUp card readers over Bluetooth LE.

> **Not affiliated with SumUp. For readers you own. Visual only — this never
> takes, authorises or records a payment.** See [docs/SAFETY.md](docs/SAFETY.md).

The toolkit talks to SumUp Air, Solo and Pin+ readers using the plaintext
display commands that the official Android app uses. It can:

* show a short text message on an Air-family reader (`display_text`, 0x010B);
* show the approved/declined result screen (`result_display`, 0x010A);
* run a purely visual "payment demo" (amount screen → result screen);
* try the Solo-only multi-line cart layout (`show_text_screen`, 0x0117);
* read firmware/serial/battery information (`get_device_info`, 0x0101);
* send experimental `launch_transaction` / `terminate_transaction` commands.

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

Requirements: Python 3.10+, [bleak](https://github.com/hbldh/bleak) 0.22+,
and a working Bluetooth LE adapter. Linux, macOS and Windows are supported by
bleak; the pairing notes below are Linux-oriented.

## Quick start

```bash
# 1. Find the reader (prints name, model, address and RSSI)
sumup-reader scan

# 2. Draw text. Keep the connection open so the screen stays visible.
sumup-reader text --address AA:BB:CC:DD:EE:FF "Hello from Python"

# 3. Show the result screen
sumup-reader result --address AA:BB:CC:DD:EE:FF            # approved
sumup-reader result --address AA:BB:CC:DD:EE:FF --declined # declined

# 4. Visual demo: amount for two seconds, then the approved screen
sumup-reader demo --address AA:BB:CC:DD:EE:FF --amount 1.23

# 5. Reader information
sumup-reader info --address AA:BB:CC:DD:EE:FF

# Solo only: try the multi-line live-cart layout
sumup-reader text --live-cart --address AA:BB:CC:DD:EE:FF "Line 1" "Line 2"
```

Options can also be placed after the subcommand (`sumup-reader text ... --address`).
`--hold N` keeps the BLE link open for N seconds (default 10 for `text` and
`result`, 5 after `demo`); the reader may blank or reset the screen when the
link drops.

## Python API

```python
import asyncio
from sumup_reader import SumUpReader, scan

async def main():
    readers = await scan(timeout=8)
    reader = await SumUpReader.connect(readers[0].device)

    print(reader.family, reader.service_uuid, reader.name)

    await reader.display_text(["Hello from Python"])
    await asyncio.sleep(5)          # keep the link up while the text is shown

    await reader.show_result(approved=True)
    await asyncio.sleep(3)

    info = await reader.device_info()
    print(info)

    await reader.disconnect()

asyncio.run(main())
```

`SumUpReader.connect()` performs the wake handshake, attempts Bluetooth
pairing, and sends `get_device_info` before returning. Pass `pair=False` to skip
the pairing attempt.

## Pairing the reader

The Air reader requires a BLE bond before it accepts writes. The toolkit calls
bleak's `pair()` after waking the reader. If the reader is still bonded to
another phone, pairing is rejected with `AuthenticationFailed` and writes fail
with ATT `0x0E` (*Unlikely Error*). Reset the reader's Bluetooth link:

1. Unplug the reader and switch it off.
2. Hold the power button until the screen shows **“Release…”**.
3. Release promptly and wait for the **beep**.
4. Run the toolkit again.

On Linux you can also pair manually:

```bash
bluetoothctl --agent NoInputNoOutput pair AA:BB:CC:DD:EE:FF
```

You may need to pair the reader with the official SumUp app again afterwards.

## How it works

See [docs/PROTOCOL.md](docs/PROTOCOL.md) for the full frame format, GATT
profiles, CRC, byte stuffing and command layouts. The Air `display_text` packet
is validated byte-for-byte against a public HCI capture:
[REVERSE-ENGINEERING.md](docs/REVERSE-ENGINEERING.md).

## Limitations

* Air `display_text` is a single short message; wrapping and character support
  are not fully characterised. Keep the first tests short and ASCII.
* `show_text_screen` (0x0117) is gated to Solo readers in the official app and
  is unverified on other hardware.
* `display_text` on Pin+ is an inference; only the Air path has a capture.
* `launch_transaction` needs a server-issued session from SumUp and will
  probably be ignored or time out without it. It cannot take a payment.
* No protected session (SECPP), no payments, no refunds, no printing.
* Firmware updates may change the protocol.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers CRC-16/XMODEM, framing, byte stuffing, command lengths, and
the captured Air display packet.

## Documentation set

* [docs/PROTOCOL.md](docs/PROTOCOL.md) — BLE profiles, frames, commands
* [docs/SAFETY.md](docs/SAFETY.md) — legal and safety notice
* [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) — pairing, blank screens
* [docs/REVERSE-ENGINEERING.md](docs/REVERSE-ENGINEERING.md) — evidence ledger

The Android app repository (`sumup-reader-toolkit-android`) ships the same
documentation set.

## License

MIT. See [LICENSE](LICENSE).
