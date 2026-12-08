"""Send a firmware image to the board over BLE ({OTA, ...} commands). DRAFT: untested.

    pip install bleak
    python tools/ota_push.py dist/micropython.bin [--name "Earth Scout"] [--chunk 512]

Stops and waits for the reply to every command (the board answers each chunk with
{OK, bytes_stored}); a lost reply is retried, the board ignores a repeated last chunk.
The mobile app has to do the same: one request in flight, never a burst.
"""
import argparse
import asyncio
import base64
import hashlib

from bleak import BleakClient, BleakScanner

NUS_RX = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"     # phone -> board (write)
NUS_TX = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"     # board -> phone (notify)


class Link:
    def __init__(self, client):
        self.client = client
        self.buf = ""
        self.replies = asyncio.Queue()
        self.step = 20

    def on_notify(self, _handle, data):
        self.buf += data.decode(errors="replace")
        while "}" in self.buf:
            end = self.buf.index("}") + 1
            msg, self.buf = self.buf[:end], self.buf[end:]
            self.replies.put_nowait(msg[msg.find("{"):])

    async def ask(self, text, timeout=5.0, retries=3):
        data = text.encode()
        for attempt in range(retries):
            while not self.replies.empty():
                self.replies.get_nowait()
            for i in range(0, len(data), self.step):
                await self.client.write_gatt_char(NUS_RX, data[i:i + self.step], response=False)
            try:
                return await asyncio.wait_for(self.replies.get(), timeout)
            except asyncio.TimeoutError:
                print("  no reply to %s..., retry %d" % (text[:24], attempt + 1))
        raise SystemExit("board did not answer %s" % text[:24])


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--name", default="Earth Scout", help="advertised name starts with this")
    ap.add_argument("--chunk", type=int, default=512, help="image bytes per {OTA, DATA} command")
    args = ap.parse_args()
    image = open(args.image, "rb").read()
    sha = hashlib.sha256(image).hexdigest()
    print("image %s: %d bytes, sha256 %s" % (args.image, len(image), sha))

    dev = await BleakScanner.find_device_by_filter(
        lambda d, adv: (d.name or adv.local_name or "").startswith(args.name), timeout=15)
    if dev is None:
        raise SystemExit("no device named '%s...' found" % args.name)
    print("connecting to %s (%s)" % (dev.name, dev.address))
    async with BleakClient(dev) as client:
        link = Link(client)
        link.step = max(20, (client.mtu_size or 23) - 3)
        await client.start_notify(NUS_TX, link.on_notify)
        print("firmware now:", await link.ask("{FWV}"))
        r = await link.ask("{OTA, BEGIN, %d, %s}" % (len(image), sha))
        if r != "{OK}":
            raise SystemExit("BEGIN refused: %s" % r)
        off = 0
        while off < len(image):
            piece = image[off:off + args.chunk]
            b64 = base64.b64encode(piece).decode()
            r = await link.ask("{OTA, DATA, %d, %s}" % (off, b64))
            if not r.startswith("{OK"):
                await link.ask("{OTA, ABORT}")
                raise SystemExit("DATA refused at %d: %s" % (off, r))
            off += len(piece)
            print("\r%3d %%  %d / %d" % (off * 100 // len(image), off, len(image)), end="", flush=True)
        print()
        r = await link.ask("{OTA, END}", timeout=30)    # hashes the slot: takes a few seconds
        print("END:", r)
        if r != "{OK}":
            raise SystemExit("update failed: %s" % r)
    print("done: the board restarts into the new firmware; reconnect and send {FWV} to check.")


if __name__ == "__main__":
    asyncio.run(main())
