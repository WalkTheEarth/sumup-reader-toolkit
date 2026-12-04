# Safety and legal notice

**Read this before using the toolkit or the app.**

## What this project is

This is an unofficial, clean-room toolkit for drawing text and result icons on
the display of a SumUp card reader that you own. It is not affiliated with,
endorsed by, or supported by SumUp.

## What it is not

* It is **not** a payment terminal. It cannot take, authorise, capture, refund
  or settle a payment. It has no SumUp account, merchant credentials, payment
  keys or server access.
* It does **not** implement the protected payment session (SECPP) or the
  server-issued transaction payloads.
* The "demo payment" feature is a purely visual sequence: it draws an amount and
  then an approved/declined icon. Nothing is recorded anywhere.

## Rules for use

1. **Only use it on hardware you own** or have explicit permission to control.
2. **Never use the approved/declined screen to convince anyone that a payment
   happened.** Presenting a fake payment confirmation to a customer, merchant,
   employer or anyone else is fraud in most jurisdictions, regardless of how
   the screen was produced.
3. Do not use it to interfere with someone else's terminal, payment flow or
   business.
4. Do not use it to bypass SumUp's fees, onboarding, KYC or security controls.
5. You are responsible for complying with the laws where you live and with the
   terms that apply to your reader. Reverse engineering for interoperability is
   permitted in some jurisdictions and restricted in others; this document is
   not legal advice.

## Practical warnings

* **Pairing reset:** pairing a reader with a new host may require resetting its
  Bluetooth link. That can remove its pairing with the official SumUp app; you
  may need to pair it again with the app afterwards.
* **Reader state:** experimenting with transaction-shaped commands can leave
  the reader in a non-idle state. Use `terminate` or power-cycle it.
* **No warranty:** firmware updates can change or remove this protocol at any
  time. The software is provided under the MIT licence, without warranty.
* **No telemetry:** the toolkit does not send data anywhere.

## Trademarks

SumUp and the SumUp logo are trademarks of SumUp Limited. This project uses the
name only to describe interoperability with hardware you own. It does not use
SumUp branding, logos or copyrighted code.
