# SumUp reader BLE protocol

This document describes the Bluetooth Low Energy protocol used by SumUp card
readers, as far as it is needed to **draw on the reader's display**. It is a
clean-room description derived from static analysis and public/hardware
observations; it is not SumUp documentation and it is not complete.

> **This protocol description is unofficial and unaffiliated with SumUp.**
> Use it only with hardware you own, and never to pretend that a payment
> happened. See [SAFETY.md](SAFETY.md).

## 1. Provenance and confidence

| Evidence | What it establishes |
|---|---|
| Static analysis of the SumUp Business Android app `com.kaching.merchant` 2.195.0 (classes `com.sumup.reader.core.*`, `com.sumup.merchant.reader.*`) | GATT UUIDs, framing, CRC, stuffing, command builders, handshake logic, wake payloads, reader-model gates |
| Positive Technologies, *mPOS terminal security* (2019), SumUp AIR1 E001 HCI capture | Exact `display_text` (0x010B) packet and CRC for a real SumUp Air |
| Live SumUp Air Pin, firmware 7.30, service `d839fc3c-84dd-4c36-9126-187b07255127` | GATT table, readable status byte, wake transition `0` → `3` → `4`, refusal of unbonded writes, device-info response, and **visual confirmation that `display_text` and `result_display` render on the screen** |
| Android app + phone camera, 2026-12-04 | Reader displayed `HELLO SUMUP` (0x010B, timeout 0), `Payment approved` and `Payment declined` (0x010A). `get_device_info` and `card_status` replies parsed successfully. `echo`, `enter_tip` and idle `terminate_transaction` were rejected |

Confidence is high for the frame format, CRC, `get_device_info`, `display_text`,
`result_display` and the connection/wake logic: the captured Air packet is
reproduced byte-for-byte by the reference implementation (`CRC = 0x3C62`), and
both display commands were seen on a physical Air Pin. The reader-specific
pairing flow is now also characterised (see section 3).

Confidence is lower for `show_text_screen` (0x0117): the app gates it to Solo
readers, and the TLV layout comes from the app builder rather than a capture.

## 2. Reader families and GATT profiles

The reader advertises a 128-bit vendor service. The app scans with a filter for
this whole list (source: `ServiceUUIDUtils`).

### 2.1 Air family ("air" profile)

| Service UUID | App model label |
|---|---|
| `d839fc3c-84dd-4c36-9126-187b07255125` | 3G / BP55 |
| `d839fc3c-84dd-4c36-9126-187b07255126` | Air Lite |
| `d839fc3c-84dd-4c36-9126-187b07255127` | Air Pin |
| `d839fc3c-84dd-4c36-9126-187b07255128` | Air Lite v2 |
| `d839fc3c-84dd-4c36-9126-187b07255129` | Air v3 |
| `d839fc3c-84dd-4c36-9126-187b07255130` | Air v4 |
| `134441a1-384e-4100-9c1d-d0cff27c5a60` | Solo |
| `2d9d68c9-52fa-407b-8a8f-ca406ac390b7` | Solo UL |

Characteristics (source: `BtSmartAirTransport`; confirmed on Air Pin):

| Role | UUID | Properties observed on Air Pin |
|---|---|---|
| write commands | `b378db85-4ec3-4daa-828e-1b99607bd6a0` | write, write-without-response |
| read/data notifications | `1f6b14c9-97fa-4f1e-aaa6-7e152fdd04f4` | read, notify, indicate |
| status / power | `22ffc547-1bef-48e2-aa87-b87e23ac0bbd` | read, notify |
| wake | `f953144b-e33a-4079-b202-e3d7c1f3dbb0` | write, write-without-response |
| optional extra | `dd1c9251-1757-4fa9-9f47-c88153f394cb` | app subscribes when present |

The transport sends and receives **raw frames** (no byte stuffing). Data
notifications are reassembled by the frame length field.

### 2.2 Pin+ / GMX family ("pinplus" profile)

| Service UUID | App model label |
|---|---|
| `bc2f4cc6-aaef-4351-9034-d66268e328f0` | Pin+ |
| `bc2f4cc6-aaef-4351-9034-d66268e328f1` | Pin+ Wuble |
| `e3bbc0ac-6ab5-4d40-a86c-f6ab146c9b4b` | Pin+ CSR |
| `e3bbc0ac-6ab5-4d40-a86c-f6ab146c9b4c` | Pin+ CSR wake fix |
| `11a7a236-d841-42d1-a99c-061c6e909bf9` | Pin+ Lite |
| `11a7a236-d841-42d1-a99c-061c6e909bfa` | Pin+ Lite v2 |
| `11a7a236-d841-42d1-a99c-061c6e909bfb` | Pin+ CLess |

For the Pin+ CSR/Lite/CLess services (`e3bbc0ac…`, `11a7a236…`):

| Role | UUID |
|---|---|
| data write + notifications | `d1f4c2d0-f8c2-4565-9349-e0312effd1ee` |
| status | `d329a8cb-b872-4c13-971b-72bca85ef0cd` |
| wake | `4e6efab4-7028-49d4-8458-95e69a93607d` |

For the plain Pin+ / Wuble services (`bc2f4cc6…`) the app uses one
characteristic for both directions:

| Role | UUID |
|---|---|
| data write + notifications | `06d1e5e7-79ad-4a71-8faa-373789f7d93c` |

Pin+ transports apply the `0x0E` byte-stuffing codec described in section 5.

> Unknown: which physical products correspond to `bc2f4cc6…` single-character
> services; the app has no separate wake/status step for them.

## 3. Connection and wake handshake

The app's sequence (`BtSmartTransport`, `PinPlusReaderDevice`):

1. Connect GATT, discover services, choose the first known service.
2. Subscribe to the status characteristic (or the data characteristic for the
   single-character Pin+ profile).
3. Read/await the status byte.
4. `0x30` (`'0'`) or `0x33` (`'3'`) → write the wake payload to the wake
   characteristic:
   - Air: the reader's Bluetooth name, UTF-8 (`ReaderParameters.b`).
   - Pin+: `CRC-16/XMODEM(name)` encoded **little-endian** (2 bytes).
5. `0x31` (`'1'`) → the reader is awake and asks for a bond. The app calls
   `BluetoothDevice.createBond()` unless already bonded.
6. `0x34` (`'4'`) → the reader is awake and considers the link ready; the app
   skips bonding and goes straight to subscribing to the data characteristic.
6. After bonding (or when already bonded), subscribe to the data
   characteristic. This was the app's "transport ready" point.
7. The app then sends `get_device_info` before marking the reader ready.

Observed on the Air Pin: status reads `0x30`, then notifications move to
`0x33`; after the wake write it becomes `0x34`. Reads of the wake value are not
acknowledged by a value change; only the status byte matters.

Timeouts in the app: 3 s for Air wake, 5–6 s for some Pin+ variants, and up to
20 s for the post-wake initialisation.

### Bonding

The Air advertises LE Secure Connections ("4.2 LESC eval" in its Device
Information service). The app does not handle a passkey itself; it relies on
Android's `createBond()`. The reader's setup flow asks the user for the
**last three digits of the reader's serial number** (for `SumUp 123`: `123`).
That value is the BLE passkey.

* **Android:** the SumUp app performs the bond through the OS. Once the phone
  is bonded, other Android apps on the same phone can reuse the OS bond —
  this is how the reference Android client was verified.
* **Linux/BlueZ:** register an agent with the `KeyboardDisplay` capability and
  return the three-digit value from `RequestPasskey`; `Device1.Pair()` then
  completes with `PAIR OK`. A reader that is already bonded to a phone may
  still drop connections from a second host during service discovery, so use
  the phone's bond (Android app) or make the desired host the only bond.

A reader that is already bonded to another phone refuses writes until pairing
is resolved. BlueZ reports `org.bluez.Error.AuthenticationFailed` for a
rejected pair, and the reader answers GATT writes with ATT error `0x0E`
(*Unlikely Error*). Reset the reader's Bluetooth link first — the official
app's troubleshooting strings describe the procedure:

1. Unplug the reader and switch it off.
2. Hold the power button until the display shows `Release…`.
3. Release promptly; a beep confirms Bluetooth was reset.

After the beep the reader can be paired from a new host. Pairing again with the
official app may be required afterwards.

> Note: on Linux, `BleakClient.pair=True` and `bluetoothctl pair` both go
> through BlueZ's agent. If the reader rejects with `AuthenticationFailed`, the
> reset above is required; there is no software workaround.

## 4. Link frame

All messages (both directions) use the same frame:

```
02 | len_hi len_lo | seq | module | command | data... | crc_hi crc_lo | 03
STX                                          ...                    ETX
```

| Field | Meaning |
|---|---|
| `02` | STX |
| `len` | Number of bytes from `module` through the end of `data` (big-endian, 14 bits). Bit 7 of `len_hi` marks a protected message; the reference implementation only sends plaintext. |
| `seq` | Sequence byte, chosen by the sender. The app starts at 1 and increments per command. |
| `module` | Command module. Reader commands use `0x01`; `0x02` = protected-session module; `0x90` = terminate transaction. |
| `command` | Command ID. |
| `data` | Command payload. |
| `crc` | CRC-16/XMODEM (poly `0x1021`, init `0`, no reflection, xorout `0`) over `len_hi len_lo seq module command data`, big-endian. |
| `03` | ETX |

CRC check values: `CRC16("123456789") = 0x31C3`.

### Example: result display

`result_display` approved, timeout 3 s, sequence 1:

```
02 00 05 01 01 0A C3 00 03 B1 39 03
```

### Example: get device info

`get_device_info` with the default 32-byte tag list (section 6.1) has
`len = 0x0022` and data `01 01 C1 C2 … DF 20`.

### Example: Air display text (captured)

The public SumUp Air capture "Please remove card", sequence `0x06`:

```
02 00 1D 06 01 0B 00 00 00 01 00 13
50 6C 65 61 73 65 20 72 65 6D 6F 76 65 20 63 61 72 64
00 FF 08
3C 62
03
```

Everything after the command ID is the `data` field. `0x13 = 18 text bytes + 1
terminator`. The reference implementation reproduces this packet exactly.

## 5. Pin+ byte stuffing

Pin+ (GMX) links do not send the frame raw. Before transmission the whole frame
is escaped and an end marker is appended (`BtSmartPinPlusEncodeUtil`):

| Input byte | Output |
|---|---|
| `0x00` | `0x0C` |
| `0x08`, `0x0A`, `0x0C`, `0x0D`, `0x0E` | `0x0E`, then `byte \| 0xF0` |
| anything else | unchanged |

End marker: `0x0E 0x0E` (older firmware) or `0x0E 0x0F` when the app enables
the newer-firmware flag for firmware >= 16786440. The end marker is not part of
the frame.

The receiver accumulates notifications until `0x0E 0x0E`, then un-escapes:
`0x0C` → `0x00`; `0x0E x` → `x & 0x0F`; trailing marker bytes vanish.

Chunking: 20-byte writes when the MTU is the default 23; the app uses 244-byte
chunks only when it negotiated MTU 247. Write with response by default.

> Unknown: whether the newer `0x0E 0x0F` end marker is required for current
> Pin+ firmware. The reference implementation uses `0x0E 0x0E`.

## 6. Commands

### 6.1 `get_device_info` — module 0x01, command 0x01

Data is the default tag list (source: `GetDeviceInfoCommand`):

```
C1 C2 C3 C4 C5 C6 C7 C8 C9 CA CB CC CD CE CF D0 DF 1F DF 20
```

Response data layout: `status_hi status_lo` followed by BER-TLV primitives.

Observed tags on Air Pin firmware 7.30:

| Tag | Meaning (app field) | Example |
|---|---|---|
| `C1` | SVPP software version | `02 00 00 07` |
| `C2` | EMV L1 kernel version | `00 00 00 00` |
| `C3` | text version | `"2.00"` |
| `C4` | EMV L2 kernel version | 12-byte value |
| `C5` | EMV configuration | 16-byte value |
| `C6` | part number | prefixed text, e.g. `PGB-GBP` |
| `C7` | terminal serial number | 5-byte value |
| `C8` | display text version | prefixed text, e.g. `en-GB` |
| `C9` | transaction state | `0x20` |
| `CA` | max payload size | `08 00` |
| `CB` | link module state | `0x01` |
| `CC` | battery percent | `0x60` = 96 % |
| `CD` | auto power-off timeout | `0xFF` |
| `CE` | base firmware version | `0x03021560` |
| `D0` | Bluetooth firmware version | `0x0000071E` |
| `DF 1F`, `DF 20` | additional vendor data | – |

The app requests this immediately after the transport is ready and updates the
reader panel when the response arrives. It does not block the ready state on
the response.

### 6.2 `display_text` — module 0x01, command 0x0B

This is the Air-family text screen. Payload (verified against the capture):

```
00 00 00 01 00 <len+1> <text bytes> 00 FF 08
```

* `len+1` is one byte: the text byte count plus the terminating NUL.
* The text in the capture is ASCII. The reader's display font may only cover a
  subset of Unicode; the reference implementation sends UTF-8.
* Maximum text: 254 bytes (the length field is one byte).
* The meaning of the `00 00 00 01 00` prefix is not documented by the app; the
  captured packet uses it unchanged. The final `FF` is followed by a timeout in
  seconds. The official app uses `00` for its persistent “SumUp PIN+” screen;
  the public capture used `08`.

**Verified on hardware:** an Air Pin (firmware 7.30) rendered `HELLO SUMUP`
after the reference Android client sent this command. The reader answered with
a command-specific frame: `02 00 05 01 01 0B 00 00 00 88 49 03`. With the
timeout byte set to `00`, `HELLO SUMUP` remained on the display across app and
camera switches until it was replaced.

Observed size limits on the same unit: 19-byte ASCII text passes;
`TAP OR INSERT £5` (17 bytes) renders correctly, including the `£` glyph;
`TAP OR INSERT £EXAMPLE` (23 bytes) returns status `0xFFF6`, the reader's
`NO_SPACE_LCD` error. The screen is effectively one short line — no wrapping
was observed. The reference clients cap plaintext at 19 bytes and report a
clear error instead of sending an oversized prompt.

The app marks this command as deprecated but still parses it; the official
reader firmware clearly supports it. The SumUp app itself uses the
backend-provided "display text" commands during checkout.

### 6.3 `result_display` — module 0x01, command 0x0A

Payload: `status 00 timeout_seconds`.

| Status | Screen |
|---|---|
| `0xC3` | approved |
| `0xC7` | declined |

The app sends it with `timeout = 3` after leaving the protected session. It is
a **drawing command only**: no transaction exists and no money moves.

**Verified on hardware:** an Air Pin displayed `Payment approved` while idle
(no transaction) after the reference Android client sent `0xC3` with a 10 s
timeout, and `Payment declined` after `0xC7`. The reader also sent a later
`0xFFFE` frame for each command; this did not prevent the screen from being
drawn. This confirms it can be used as a purely visual result screen.

### 6.4 `show_text_screen` — module 0x01, command 0x17

**Solo-only in the official app.** `LiveCartOnSoloAvailableUseCase` requires the
saved reader type to be SOLO, the feature flag to be on, and firmware
`>= 3.3.21.1`. The reference implementation exposes it as `live_cart=True` for
experiments; Air readers ignore it (the ACK still arrives).

Frame data:

```
<tlv_len:2> <TLV>
```

TLV (BER length encoding, one-byte tags):

```
C0 01 00              screen timeout (0)
C1 01 00              abort control (0)
E0 <len>              text block container
   E1 <len>           one text block
      C0 <len> <utf8> text
      C5 01 <align>   x alignment: 00 centered, 01 start, 02 end
      C7 01 <align>   y alignment: 00 centered, 01 start, 02 end
      C6 01 <y>       y coordinate in pixels
```

The app lays rows out with `y = index * 48`, a separator at `y = 208`, and a
total label at `y = 240`. The screen is roughly 240 px tall; the reference
implementation allows six lines (five plus a bottom label). Coordinates are
inferred from the app's layout code, not measured.

On the tested Air Pin, `0x0117` was acknowledged with status `0xFFF6`
(`NO_SPACE_LCD`) and did not change the screen. It is not usable as a
positioned-text or multi-line layout on that model.

### 6.5 `leave_protected_session` — module 0x02, command 0x02

Empty payload. The app sends this before showing the result screen and when
abandoning a protected payment flow. It is safe to try before
`result_display` (`leave_first=True`).

### 6.6 `terminate_transaction` — module 0x90, command 0x01

Empty payload. Sent to abort the payment flow / return the reader to idle. On
the tested idle Air Pin it was rejected with `0xFFFA`; it is kept as a protocol
note, not exposed by the reference app.

### 6.7 `launch_transaction` — module 0x01, command 0x1F (experimental)

Built by `LaunchTransactionCommand`:

```
3C 01 <04 offline | 05 online> <tlv_len:2> <TLV>
```

TLV:

```
F1 <len>
   9F 4E <len> <merchant info ASCII, max 20 bytes>
   81 04 <amount in cents, big-endian>
   [E5 <len> C4 02 00 00]        only when offline
F2 <len>
   C1 01 <random byte>
```

The official app sends this after an `init_transaction` payload obtained from
SumUp's backend. Without that session the reader may ignore the command, time
out, or reject it. It is included for experiments only; **it cannot take a
payment**.

### 6.8 `enter_tip` — module 0x01, command 0x1D (not exposed by the reference clients)

Payload: two-byte TLV length, then:

```
C0 04 <total in cents, 4 bytes>
E0 <len> <rate TLVs...>          rates: EA <len> C3 01 <pct> C4 04 <cents>
```

or, without custom rates, the app's fixed 1/2/3 % screen:

```
C0 04 <total> E1 12 C5 04 00000064 C5 04 000000C8 C5 04 0000012C
```

On the tested Air Pin an idle `0x011D` returned `0xFFFA` and did not draw a
screen, so the reference Android app does not expose it. It is likely
transaction-gated.

### 6.9 `echo` — module 0x01, command 0xFE

The app's echo uses data `<2-byte timeout><payload>`. On the tested Air Pin a
plain `PING` payload returned `0xFFAB`; with the timeout prefix the command was
not pursued further. It is not exposed by the reference app.

### 6.10 `card_status` — module 0x01, command 0x04 (presence only)

The Air Pin accepts an **empty payload** and answers with
`02 00 06 <seq> 01 04 00 00 00 00 <crc> 03` (status OK + two flag bytes). The
app's `CardStatus` parser interprets the response as:

* bytes 6–7: response status (`00 00` = OK; `FF D5` = card mute);
* byte 8: bit 1 = chip card available, bit 64 = chip source, bit 128 =
  magnetic-stripe source.

With a **Mifare Classic 1k** on the antenna the reply was all-zero: the reader
did not detect it. This is an EMV card-presence query, not a general-purpose
NFC reader, and it exposes no card data. No card-reading/APDU capability is
implemented by this toolkit. The reference Android app queries this on connect
and on demand via **Check card**.

## 7. Responses

### Generic acknowledgement

The reader normally answers a command with:

```
02 00 04 <seq> 80 01 00 00 <crc> 03
```

Observed for `display_text`, `get_device_info` and `result_display`. The app
treats module `0x80`, command `0x01` as a transport state transition, not as
the command's data response.

### Command response

Commands that return data (for example `get_device_info`) send a second frame
with the same sequence byte, the same module/command as the request, and
`data` beginning with a two-byte status (`00 00` = success). Unsolicited reader
events use module `0x81`.

The reference clients wait for the module/command-specific response and fall
back to the generic ACK. The Android app now completes the request as soon as
the generic ACK arrives and treats any later module/command frame as a
separate reader event, so a fast second tap is not blocked by the 1 s grace
window. They do not automatically retry on sequence errors; reconnect if the
link becomes confused.

## 8. Security model (for display work)

* The link layer is standard BLE. The Air uses LE Secure Connections / Just
  Works; the firmware name-derived wake value is not a secret (it is the
  advertised name).
* Display commands are plaintext. Anyone bonded to the reader can draw on it.
* The official payment flow uses a protected session and server-issued payloads
  (SECPP). Those payloads are not reproducible from the app alone; no keys are
  included here.
* `result_display` is a drawing primitive, not a payment result. It does not
  create, authorise or settle anything.
* Do not use these commands to mislead a customer, merchant or anyone else into
  believing that a payment was made.

## 9. Open questions

1. Does `0x010B display_text` work on Pin+ / Solo? It is confirmed on Air; the
   reference clients use it for every family, but only the Air path has a
   hardware test.
2. How does the Air display wrap long text? It does not appear to wrap: the
   buffer rejects >~19 bytes with `0xFFF6`. Character coverage is only known
   for ASCII and `£`.
3. Do Air readers accept a second bond while already bonded to a phone? In our
   test a second Linux bond completed but subsequent connections were dropped;
   more hardware is needed to separate firmware behaviour from host quirks.
4. Is the newer `0x0E 0x0F` end marker required for current Pin+ firmware?
5. Do Solo readers use the same Air characteristics under service
   `134441a1…`? This is inferred from `TransportFactory` and not hardware-tested.
6. Does `launch_transaction` display an amount without the server-provided
   `init_transaction` payload?
7. Is there an undiscovered bitmap/display-image command? None appears in the
   app's command table, and the `DISPLAY_IMAGE` string in the dex is an
   unrelated EAC/ASN.1 tag. The known plaintext interface is text-only.
