# Troubleshooting

## The reader does not appear in the scan

* Make sure Bluetooth is enabled.
* Make sure the reader is powered on. Some readers stop advertising when they
  are fully off.
* On Android 12+, grant **Nearby devices** (`BLUETOOTH_SCAN` and
  `BLUETOOTH_CONNECT`). On older Android, grant location permission.
* On Linux, check the adapter: `bluetoothctl show`. If it is soft-blocked:
  `rfkill list` and `rfkill unblock bluetooth`.
* The scan filters by SumUp service UUIDs; a reader that is connected to
  another central may not advertise until it disconnects.

## Connection fails or writes return "Unlikely Error" (ATT 0x0E)

This almost always means **the reader is not bonded to this host**.

1. Pair with the reader's passkey: the SumUp app asks for the **last three
   digits of the reader's serial number** during setup (for `SumUp 123`, that
   is `123`). Use that value as the BLE passkey.
   * Android: pair it in the SumUp app first; other apps on the same phone can
     then reuse the OS bond.
   * Linux: run a BlueZ agent that returns the value from `RequestPasskey`
     (capability `KeyboardDisplay`), then `Device1.Pair()`. Our test with
     `123` reached `PAIR OK`.
2. If pairing fails with `AuthenticationFailed`, the reader is probably still
   bonded to another phone. Reset its Bluetooth link:
   1. Unplug the reader and switch it off.
   2. Hold the power button until the display shows **“Release…”**.
   3. Release promptly and wait for the **beep**.
   4. Scan, pair and connect again.
3. A reader that is already bonded to a phone may accept a second bond but drop
   later connections from the second host. Use the phone's existing bond
   (Android app), or reset and make the desired host the only bond.
4. After the reset you may need to pair the reader with the official SumUp app
   again for normal payments.

## The reader connects but the screen stays blank

* Keep the connection open. The reference implementations hold the link after
  sending a command (`--hold` in the Python CLI). Disconnecting can blank or
  reset the screen.
* Use the right command for the reader family:
  * Air / Air Lite / 3G: `display_text` (0x010B). This is the default in both
    clients.
  * Solo: try `show_text_screen` (0x0117, `--live-cart`).
  * Pin+: `display_text` is the only text command the clients attempt; it is
    unverified on Pin+ hardware.
* Make the reader wake first. The status byte `0x30`/`0x33` means it is asleep;
  the client writes the name-derived wake value. If the reader stays asleep,
  the write is being rejected or the reader name is wrong.
* `0x010B` is a single-message command, not a multi-line layout. Keep text
  short: the Air accepts about 19 bytes. `TAP OR INSERT £5` fits;
  `TAP OR INSERT £EXAMPLE` returns `0xFFF6` (`NO_SPACE_LCD`). The `£` glyph
  works. Shorten the text if the screen stays unchanged and the reply carries
  `FF F6`.

## The generic ACK arrives but there is no specific reply

The reader first sends `02 00 04 <seq> 80 01 00 00 <crc> 03`. The clients treat
this as an acknowledgement and wait about one second for a command-specific
reply, then return the ACK. A missing specific reply does not necessarily mean
the command was ignored.

## "Invalid sequence number" or the link gets confused

The sequence byte must match between request and reply. Reconnect to reset the
reader's state. Both clients use one command at a time; do not fire commands in
parallel.

## Linux: pairing prompt or agent problems

* `bluetoothctl` needs a registered agent. `--agent NoInputNoOutput` is the
  usual choice for Just Works devices.
* Run `bluetoothctl` in a desktop session or with the BlueZ agent running; a
  headless SSH session without an agent may fail to pair.
* `btmon` requires root and is optional.

## Android: nothing happens after tapping a reader

* Accept the system pairing dialog if it appears.
* Check the log pane at the bottom of the app.
* Grant **Nearby devices** permission; without it, scanning and connecting fail
  silently or throw a `SecurityException`.
* Some Android devices need a few seconds after `createBond()` before GATT is
  usable. The app polls the bond state for up to 20 seconds.

## The reader stays in a payment/transaction state

Send `terminate` (Python CLI: `sumup-reader terminate`; the Android app does
not expose it yet) or power-cycle the reader.
