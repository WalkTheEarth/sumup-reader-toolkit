"""Protocol self-checks.  Run with: python3 -m unittest discover -s tests"""

import unittest

from sumup_reader import protocol as p


class CrcTests(unittest.TestCase):
    def test_xmodem_check_value(self):
        self.assertEqual(p.crc16(b"123456789"), 0x31C3)

    def test_bitwise_matches_table(self):
        for data in (b"", b"\x00", b"\xff", b"SumUp", bytes(range(256))):
            crc = 0
            for byte in data:
                crc ^= byte << 8
                for _ in range(8):
                    crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
            self.assertEqual(p.crc16(data), crc)


class FrameTests(unittest.TestCase):
    def test_result_display_approved(self):
        raw = p.show_result(True, seq=1, timeout_seconds=3)
        self.assertEqual(raw.hex(" ").upper(), "02 00 05 01 01 0A C3 00 03 B1 39 03")
        message = p.parse_frame(raw)
        self.assertEqual((message.module, message.command), (0x01, 0x0A))
        self.assertEqual(message.data, b"\xC3\x00\x03")

    def test_result_display_declined(self):
        message = p.parse_frame(p.show_result(False, seq=7))
        self.assertEqual(message.seq, 7)
        self.assertEqual(message.data[0], 0xC7)

    def test_get_device_info(self):
        message = p.parse_frame(p.get_device_info())
        self.assertEqual((message.module, message.command), (0x01, 0x01))
        self.assertEqual(message.data, p.GET_DEVICE_INFO_TAGS)

    def test_all_zeros_payload_round_trip(self):
        raw = p.frame(0x01, 0x02, b"\x00" * 160, seq=0xFF)
        self.assertEqual(p.parse_frame(raw).data, b"\x00" * 160)


class StuffingTests(unittest.TestCase):
    def test_round_trip(self):
        payload = bytes.fromhex("00 08 0A 0C 0D 0E 01 02 FF 10 00 0E")
        self.assertEqual(p.unstuff(p.stuff(payload)), payload)

    def test_stuff_examples(self):
        self.assertEqual(p.stuff(b"\x00"), bytes.fromhex("0C 0E 0E"))
        self.assertEqual(p.stuff(b"\x08"), bytes.fromhex("0E F8 0E 0E"))
        self.assertEqual(p.stuff(b"\x0E"), bytes.fromhex("0E FE 0E 0E"))
        self.assertEqual(p.stuff(b"\x01", new_firmware=True), bytes.fromhex("01 0E 0F"))


class TextScreenTests(unittest.TestCase):
    def test_air_display_text_matches_public_capture(self):
        # Positive Technologies 2019 mPOS report: SumUp AIR1 E001, HCI capture.
        raw = p.display_text("Please remove card", seq=0x06)
        self.assertEqual(
            raw.hex(" ").upper(),
            "02 00 1D 06 01 0B 00 00 00 01 00 13 50 6C 65 61 73 65 20 72 65 6D "
            "6F 76 65 20 63 61 72 64 00 FF 08 3C 62 03",
        )
        self.assertEqual(p.crc16(raw[1:-3]), 0x3C62)

    def test_show_text_structure(self):
        message = p.parse_frame(p.show_text(["Hello", "World"], seq=4))
        self.assertEqual((message.module, message.command), (0x01, 0x17))
        inner_len = int.from_bytes(message.data[:2], "big")
        inner = message.data[2:]
        self.assertEqual(inner_len, len(inner))
        self.assertTrue(inner.startswith(bytes.fromhex("C0 01 00 C1 01 00 E0")))
        self.assertIn(b"Hello", inner)
        self.assertIn(b"World", inner)

    def test_show_text_limits_rows(self):
        message = p.parse_frame(p.show_text([f"line{i}" for i in range(10)]))
        inner = message.data[2:]
        self.assertEqual(inner.count(0xE1), 6)

class DeviceInfoTests(unittest.TestCase):
    def test_parse_real_air_pin_response(self):
        # Captured from a SumUp Air Pin, firmware 7.30, service ...5127.
        raw = bytes.fromhex(
            "0200740101010000c10402000007c20400000000c304322e3030c40c800000255047422d"
            "47425021c510b267015100020df0fd0b16545c000000c60c8000003a5047422d47425022"
            "c70562bb059c5cc80b80000004656e2d47427c20c90120ca020800cb0101cc0160cd01ff"
            "ce0403021560d0040000071e927703"
        )
        message = p.parse_frame(raw)
        info = p.parse_device_info(message)
        self.assertEqual(info[0xC1], bytes.fromhex("02 00 00 07"))
        self.assertEqual(info[0xCC], b"\x60")
        self.assertEqual(info[0xCE], bytes.fromhex("03 02 15 60"))
        self.assertEqual(info[0xD0], bytes.fromhex("00 00 07 1e"))
        self.assertIn("battery=96%", p.describe_device_info(info))

    def test_launch_transaction_lengths(self):
        message = p.parse_frame(p.launch_transaction(1234, merchant_info="Test Shop", seq=9))
        self.assertEqual((message.module, message.command), (0x01, 0x1F))
        data = message.data
        self.assertEqual(data[0], 0x3C)
        inner_len = int.from_bytes(data[3:5], "big")
        self.assertEqual(inner_len, len(data[5:]))
        self.assertEqual(data[5], 0xF1)
        self.assertIn((1234).to_bytes(4, "big"), data)


if __name__ == "__main__":
    unittest.main()
