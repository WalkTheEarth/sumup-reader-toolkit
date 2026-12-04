# How this was reverse engineered

This project is an independent reimplementation. No SumUp source code,
decompiled code or proprietary binary is redistributed. The goal was narrow:
find the plaintext commands that draw on the reader display.

## Target

* App: SumUp Business / `com.kaching.merchant` 2.195.0 (versionCode 263341633),
  APKM bundle from APKMirror.
* Relevant code: `com.sumup.reader.core.*` (classes16.dex), with the merchant
  reader module in classes11/20/21.
* Method: JADX decompilation for reading, plus DEX string searches for UUIDs,
  class names and command constants.
* Hardware: SumUp Air Pin, random address, firmware 7.30,
  service `d839fc3c-84dd-4c36-9126-187b07255127`.
* Public evidence: Positive Technologies, *mPOS terminal security* (2019),
  which contains an HCI capture of a SumUp AIR1 E001 displaying
  "Please remove card".

## Evidence ledger

| Source (decompiled class) | What it established |
|---|---|
| `ServiceUUIDUtils` | Complete reader service UUID list and model labels |
| `BtSmartAirTransport` | Air GATT characteristic UUIDs and raw (un-stuffed) transport |
| `BtSmartPinPlusTransport` | Pin+ GATT UUIDs, byte-stuffing, CRC-of-name wake payload |
| `BtSmartTransport` | Connection state machine, status-byte meanings, write/notify flow, chunking, MTU |
| `BtSmartPinPlusEncodeUtil` | `0x0C`/`0x0E` escaping and end marker |
| `ChunkUtil` | 20-byte (or 244-byte with MTU 247) chunking |
| `CRC16` | Table-driven CRC-16/XMODEM, big-endian append |
| `Utils` / `BaseMessage` | STX/length/seq/module/command/data/CRC/ETX frame |
| `SecppUtils` | Two-byte length + type header for some commands; protected-message rejection |
| `PinPlusAdapter` | Command send path, sequence counter, 0x0101/0x010A/0x0117 etc. |
| `PinPlusReaderThread` | Command set, timeouts, leave-protected-then-result order |
| `LiveCartCommand` | 0x0117 TLV layout (Solo text screen) |
| `ResultDisplayCommand` | 0x010A approved (`0xC3`) / declined (`0xC7`) payload |
| `LaunchTransactionCommand` | 0x011F amount/merchant TLV |
| `ReaderCommandTypeMapper` | Command ID table and command names |
| `ReaderCoreManager` / `ReaderPreferencesManager` | Reader name/address/service wiring; saved reader type |
| `LiveCartOnSoloAvailableUseCase` | Why 0x0117 is Solo-only (type + firmware >= 3.3.21.1) |
| `PinPlusDeviceInfo` | `get_device_info` response tags |
| Android resource dump | Official reset steps: unplug, power off, hold power until “Release…”, release, beep |

## Hardware observations

* GATT table on the Air Pin matched `BtSmartAirTransport` exactly, except that
  the optional `dd1c9251…` characteristic was absent and an unrelated
  `d353144b…` write characteristic was present.
* Status characteristic is readable: `0x30` asleep, `0x33` transitions after
  connecting, `0x34` awake/ready. The app only starts the bond flow for `0x31`
  (`'1'`); `0x34` (`'4'`) is treated as already ready.
* Writing the reader's BLE name to the wake characteristic produced the
  `0x30/0x33 → 0x34` transition.
* Unbonded writes to the data characteristic failed with ATT `0x0E`
  (*Unlikely Error*). Pairing required the **last three digits of the reader's
  serial number** (the SumUp app asks for this during setup; for `SumUp 123`
  the value is `123`). A BlueZ agent returning that passkey completed
  `Device1.Pair()` with `PAIR OK`.
* The Android reference client reused the phone's existing OS bond and then
  successfully sent `display_text` and `result_display`. The phone camera
  confirmed the reader screen showed **HELLO SUMUP**, **Payment approved** and
  **Payment declined**. With the display timeout byte set to `0`, the text
  remained on screen until it was replaced. The reader answered `0x010B` with
  a command-specific frame (`02 00 05 01 01 0B 00 00 00 88 49 03`).
* `get_device_info` returned a valid TLV response (application firmware
  2.0.0.7, Bluetooth firmware 7.30, battery, serial, part number).
* `echo` (0x01FE), `enter_tip` (0x011D) and an idle `terminate_transaction`
  (0x9001) were rejected with `0xFFAB`, `0xFFFA` and `0xFFFA` respectively. They
  are likely transaction-gated and are not exposed in the reference app.
* `card_status` (0x0104) accepted an empty payload and returned status OK plus
  two flag bytes. With a Mifare Classic 1k on the antenna the flags were zero:
  the interface is EMV-oriented and does not read Mifare cards.
* `display_text` limits: 19 bytes passed, 23 bytes returned `0xFFF6`
  (`NO_SPACE_LCD`); the `£` glyph rendered in `TAP OR INSERT £5`. The
  Solo-style `0x0117` layout was rejected with the same error on the Air.
* No bitmap/image command was found. The `DISPLAY_IMAGE` string in
  classes18.dex belongs to BouncyCastle's EAC/ASN.1 tag constants, not to the
  reader protocol.
* A second host (Linux) could complete pairing while the reader was bonded to
  the phone, but subsequent connections were dropped during service discovery.
  The reader appears to prefer a single active bond; the phone + Android app
  path is the verified one.

## Validation

The reference Python implementation reconstructs the public Air capture
exactly:

```
02 00 1D 06 01 0B 00 00 00 01 00 13
50 6C 65 61 73 65 20 72 65 6D 6F 76 65 20 63 61 72 64
00 FF 08 3C 62 03
```

`crc16("123456789") = 0x31C3` (CRC-16/XMODEM check value). The packet CRC
`0x3C62` is reproduced by the implementation.

On a physical Air Pin (firmware 7.30) the reference Android client displayed
`HELLO SUMUP` via `display_text` (0x010B) and `Payment approved` via
`result_display` (0x010A); both were photographed through a phone camera. The
reader also returned a command-specific reply to 0x010B, not just the generic
`0x8001` acknowledgement.

## What remains unknown

See section 9 of [PROTOCOL.md](PROTOCOL.md). The main open questions are
whether 0x010B works on Pin+/Solo, how the Air wraps long text, and whether a
reader can keep more than one bond at a time.

## Clean-room note

The toolkit was written from the observed packet formats and constants. It
contains no copied decompiled methods, resource files or assets from the SumUp
app.
