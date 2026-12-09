"""Send a firmware image (or a random test file) to the board over BLE. Needs a PC with Bluetooth LE.

    pip install bleak
    python tools/ota_push.py dist/micropython.bin            # real update, the board reboots into it
    python tools/ota_push.py --test dist/micropython.bin     # transfer test: verified, NOT installed
    python tools/ota_push.py --test --test-size 1700000      # random data, no file needed

--test works on the stock single-app firmware too (the data is only received and hashed, not stored),
so the BLE speed can be measured before the two-slot build exists. On a two-slot build --test also
writes the idle slot and checks it by reading it back, but does not switch to it.

Protocol (docs/ota.md): {OTA, BEGIN, size, sha256[, T]} on the Nordic UART text link, then binary frames
(u32 offset | u16 length | data) written without response to the OTA data characteristic with a window of
WINDOW bytes in flight, acks (u8 status | u32 value) notified on the OTA ack characteristic, then
{OTA, END[, T]}. The mobile app has to implement the same sequence.
"""
import argparse
import asyncio
import hashlib
import os
import struct
import time

from bleak import BleakClient, BleakScanner

NUS_RX = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"     # phone -> board (write)
NUS_TX = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"     # board -> phone (notify)
OTA_DATA = "7C5B0002-6B1E-4C3E-9A52-2E5C0A7D0001"   # binary image frames (write without response)
OTA_ACK = "7C5B0003-6B1E-4C3E-9A52-2E5C0A7D0001"    # acks (notify)
ACK_OK, ACK_GAP, ACK_ERR = 0, 1, 2
ERRORS = ("VALUE", "NOOTA", "SIZE", "STATE", "OFFSET", "HASH")
HDR = 6


class Link:
    def __init__(self, client):
        self.client = client
        self.text = ""
        self.replies = asyncio.Queue()
        self.acked = 0              # bytes the board confirmed
        self.rewind = None          # offset to resend from after a GAP ack
        self.error = None
        self.ack_event = asyncio.Event()
        self.step = 20

    def on_text(self, _h, data):
        self.text += data.decode(errors="replace")
        while "}" in self.text:
            end = self.text.index("}") + 1
            msg, self.text = self.text[:end], self.text[end:]
            self.replies.put_nowait(msg[msg.find("{"):])

    def on_ack(self, _h, data):
        status, value = struct.unpack("<BI", bytes(data[:5]))
        if status == ACK_OK:
            self.acked = max(self.acked, value)
        elif status == ACK_GAP:
            self.rewind = value
            self.acked = max(self.acked, value)
        else:
            self.error = ERRORS[value] if value < len(ERRORS) else str(value)
        self.ack_event.set()

    async def ask(self, text, timeout=10.0):
        while not self.replies.empty():
            self.replies.get_nowait()
        data = text.encode()
        for i in range(0, len(data), self.step):
            await self.client.write_gatt_char(NUS_RX, data[i:i + self.step], response=False)
        try:
            return await asyncio.wait_for(self.replies.get(), timeout)
        except asyncio.TimeoutError:
            raise SystemExit("board did not answer %s" % text[:30])


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?", help="firmware .bin (omit with --test-size)")
    ap.add_argument("--name", default="Earth Scout", help="advertised name starts with this")
    ap.add_argument("--test", action="store_true", help="transfer test: verify, do not install or reboot")
    ap.add_argument("--test-size", type=int, help="use this many random bytes instead of a file")
    ap.add_argument("--window", type=int, default=16384, help="bytes in flight (default 16384)")
    ap.add_argument("--payload", type=int, help="image bytes per frame (default: from the MTU)")
    args = ap.parse_args()
    if args.test_size:
        image = os.urandom(args.test_size)
        args.test = True
    elif args.image:
        image = open(args.image, "rb").read()
    else:
        ap.error("give an image file or --test-size")
    sha = hashlib.sha256(image).hexdigest()
    print("image: %d bytes, sha256 %s%s" % (len(image), sha, "  (TEST: will not be installed)" if args.test else ""))

    dev = await BleakScanner.find_device_by_filter(
        lambda d, adv: (d.name or adv.local_name or "").startswith(args.name), timeout=15)
    if dev is None:
        raise SystemExit("no device named '%s...' found" % args.name)
    print("connecting to %s (%s)" % (dev.name, dev.address))
    async with BleakClient(dev) as client:
        link = Link(client)
        mtu = client.mtu_size or 23
        link.step = max(20, mtu - 3)
        payload = args.payload or max(20, mtu - 3 - HDR)
        print("MTU %d -> %d image bytes per packet%s" % (
            mtu, payload, "  (small! the link did not negotiate a large MTU: this will be slow)" if mtu < 100 else ""))
        await client.start_notify(NUS_TX, link.on_text)
        await client.start_notify(OTA_ACK, link.on_ack)
        print("firmware now:", await link.ask("{FWV}"))
        r = await link.ask("{OTA, BEGIN, %d, %s%s}" % (len(image), sha, ", T" if args.test else ""))
        if r != "{OK}":
            raise SystemExit("BEGIN refused: %s" % r)

        t0 = time.time()
        sent = 0
        last_progress = time.time()
        last_acked = 0
        while link.acked < len(image):
            if link.error:
                raise SystemExit("board reported error %s" % link.error)
            if link.rewind is not None:         # frame lost: resend from where the board is
                sent, link.rewind = link.rewind, None
            # fill the window
            burst = 0
            while sent < len(image) and sent - link.acked < args.window and link.rewind is None:
                piece = image[sent:sent + payload]
                await client.write_gatt_char(OTA_DATA, struct.pack("<IH", sent, len(piece)) + piece,
                                             response=False)
                sent += len(piece)
                burst += 1
                if burst >= 8:
                    await asyncio.sleep(0)      # let acks be processed
                    burst = 0
            link.ack_event.clear()
            try:
                await asyncio.wait_for(link.ack_event.wait(), 0.5)
            except asyncio.TimeoutError:
                pass
            if link.acked > last_acked:
                last_acked = link.acked
                last_progress = time.time()
                el = time.time() - t0
                print("\r%3d %%  %d / %d bytes  %.1f KB/s  " % (
                    link.acked * 100 // len(image), link.acked, len(image), link.acked / 1024 / max(el, 0.001)),
                    end="", flush=True)
            elif time.time() - last_progress > 2.0:
                print("\n  no ack for 2 s: resending from %d" % link.acked)
                sent = link.acked
                last_progress = time.time()
        el = time.time() - t0
        print("\ntransfer: %.1f s, %.1f KB/s" % (el, len(image) / 1024 / el))
        print("verifying (the board reads the slot back and hashes it)...")
        r = await link.ask("{OTA, END%s}" % (", T" if args.test else ""), timeout=60)
        print("END:", r)
        if r != "{OK}":
            raise SystemExit("update failed: %s" % r)
    if args.test:
        print("test transfer OK: the board has the same sha256 as the file; nothing was installed.")
    else:
        print("done: the board restarts into the new firmware; reconnect and send {FWV} to check.")


if __name__ == "__main__":
    asyncio.run(main())
