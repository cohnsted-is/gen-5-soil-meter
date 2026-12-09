"""Host-side test of ota.py against a fake partition (runs on a PC, not on the board).

    python tools/test_ota_host.py
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ota                      # noqa: E402  (imports fine without esp32)


class FakePartition:
    def __init__(self, size):
        self.data = bytearray(b"\xff" * size)
        self.boot_set = False
        self.writes = 0

    def info(self):
        return (0, 0x11, 0x310000, len(self.data), "ota_1", False)

    def writeblocks(self, blk, buf):
        assert len(buf) % ota.BLOCK == 0
        self.data[blk * ota.BLOCK:blk * ota.BLOCK + len(buf)] = buf
        self.writes += 1

    def readblocks(self, blk, buf):
        buf[:] = self.data[blk * ota.BLOCK:blk * ota.BLOCK + len(buf)]

    def set_boot(self):
        self.boot_set = True


def push(u, image, chunk, dup=False):
    off = 0
    while off < len(image):
        piece = image[off:off + chunk]
        u.write(off, piece)
        if dup:
            u.write(off, piece)         # phone resends because an ack was lost
        off += len(piece)


fails = 0


def check(name, cond):
    global fails
    print("[%s] %s" % ("PASS" if cond else "FAIL", name))
    fails += 0 if cond else 1


def expect_err(name, fn, code):
    try:
        fn()
        check(name + " (no error raised)", False)
    except ota.OTAError as e:
        check("%s -> %s" % (name, e), str(e) == code)


image = os.urandom(100_000)             # not a multiple of 4096
sha = hashlib.sha256(image).hexdigest()

# good update, odd chunk size, with duplicate chunks
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha)
push(u, image, 512 + 37, dup=True)
u.end()
check("image stored byte for byte", bytes(p.data[:len(image)]) == image)
check("rest of the last block is 0xFF", set(p.data[len(image):-(-len(image) // 4096) * 4096]) <= {0xFF})
check("set_boot called", p.boot_set)
check("updater inactive after end", not u.active)

# chunk size that is a multiple of the block
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha.upper())        # upper-case hash is accepted
push(u, image, 4096)
u.end()
check("4096-byte chunks", bytes(p.data[:len(image)]) == image and p.boot_set)

# errors
p = FakePartition(0x300000)
u = ota.Updater(p)
expect_err("write before begin", lambda: u.write(0, b"x"), "STATE")
expect_err("size 0", lambda: u.begin(0, sha), "VALUE")
expect_err("short hash", lambda: u.begin(10, "abc"), "VALUE")
expect_err("non-hex hash", lambda: u.begin(10, "z" * 64), "VALUE")
expect_err("image bigger than slot", lambda: u.begin(0x300001, sha), "SIZE")
u.begin(len(image), sha)
u.write(0, image[:1000])
expect_err("gap in offsets", lambda: u.write(2000, b"x" * 10), "OFFSET")
expect_err("end before all data", u.end, "SIZE")
expect_err("more data than announced", lambda: u.write(1000, image), "SIZE")
u.abort()
expect_err("write after abort", lambda: u.write(0, b"x"), "STATE")

p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha)
bad = bytearray(image)
bad[5000] ^= 1                          # one flipped bit in transfer
push(u, bytes(bad), 500)
expect_err("corrupted stream", u.end, "HASH")
check("set_boot NOT called after a bad hash", not p.boot_set)

p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha)
push(u, image, 500)
orig = p.readblocks
def flaky(blk, buf):                    # flash returns a wrong byte on read-back
    orig(blk, buf)
    if blk == 3:
        buf[0] ^= 0xFF
p.readblocks = flaky
expect_err("flash read-back mismatch", u.end, "HASH")
check("set_boot NOT called after a failed read-back", not p.boot_set)

# overlapping resend: a chunk that starts before what is stored keeps only its new part
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha)
u.write(0, image[:1000])
check("overlap: new part stored", u.write(500, image[500:1500]) and u.written == 1500)
check("old data reports stale", u.write(0, image[:1000]) is False)
u.write(1500, image[1500:])
u.end()
check("overlapping resends give the right image", bytes(p.data[:len(image)]) == image)


# ---- windowed binary transfer over a lossy link (what ota_push.py / the app do) ----
import random
import struct


def frame(off, data):
    return struct.pack("<IH", off, len(data)) + data


def transfer(image, mtu_payload, window, loss, seed, join=False):
    """Sender with a sliding window against Updater.feed(); frames and acks are dropped
    with probability `loss`. Returns (updater, partition, rounds)."""
    rnd = random.Random(seed)
    p = FakePartition(0x300000)
    u = ota.Updater(p)
    u.begin(len(image), hashlib.sha256(image).hexdigest())
    acked = 0           # what the board confirmed
    sent = 0            # next offset to send
    rounds = 0
    while acked < len(image):
        rounds += 1
        assert rounds < 100000, "transfer does not converge"
        acks = []
        batch = b""
        while sent < len(image) and sent - acked < window:
            piece = image[sent:sent + mtu_payload]
            fr = frame(sent, piece)
            sent += len(piece)
            if rnd.random() < loss:
                continue                        # lost on the air
            if join:
                batch += fr
            else:
                a = u.feed(fr)
                if a:
                    acks.append(a)
        if join and batch:
            a = u.feed(batch)
            if a:
                acks.append(a)
        if not acks:                            # nothing came back: sender timeout, resend from acked
            sent = acked
            if u.active:                        # a resend of old data makes the board ack again
                a = u.feed(frame(max(0, acked - 1), image[max(0, acked - 1):acked] or b""))
                if a:
                    acks.append(a)
        for a in acks:
            if rnd.random() < loss:
                continue                        # ack lost
            status, value = struct.unpack("<BI", a)
            if status == ota.ACK_OK:
                acked = max(acked, value)
            elif status == ota.ACK_GAP:
                sent = value                    # rewind to what the board expects
                acked = max(acked, value)
            else:
                raise AssertionError("board error %s" % ota.ERRORS[value])
    u.end()
    return u, p, rounds


img = os.urandom(300_000)
for name, kw in (("clean link", dict(loss=0.0)),
                 ("5 % loss", dict(loss=0.05)),
                 ("20 % loss", dict(loss=0.2)),
                 ("5 % loss, frames joined", dict(loss=0.05, join=True))):
    u, p, rounds = transfer(img, 239, 16384, seed=1, **kw)
    check("windowed transfer, %s (%d rounds)" % (name, rounds),
          bytes(p.data[:len(img)]) == img and p.boot_set)

# a frame for a different size than announced -> ACK_ERR, update aborted
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(1000, hashlib.sha256(b"x" * 1000).hexdigest())
a = u.feed(frame(0, b"x" * 1200))
check("oversize frame -> ACK_ERR SIZE", struct.unpack("<BI", a) == (ota.ACK_ERR, ota.ERRORS.index("SIZE")) and not u.active)

# ack cadence: about one ack per ACK_EVERY bytes, one at the very end
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(img), hashlib.sha256(img).hexdigest())
n_acks = sum(1 for off in range(0, len(img), 239) if u.feed(frame(off, img[off:off + 239])))
check("ack count (%d for %d bytes)" % (n_acks, len(img)), len(img) // (ota.ACK_EVERY + 239) <= n_acks <= len(img) // ota.ACK_EVERY + 1)

# test mode: verified but the boot slot is not changed
p = FakePartition(0x300000)
u = ota.Updater(p)
u.begin(len(image), sha)
push(u, image, 500)
u.end(arm=False)
check("end(arm=False) verifies without set_boot", not p.boot_set and not u.active)

# test transfer on a single-slot board: received and hashed, never stored or armed
u = ota.Updater()
u.begin(len(image), sha, test=True)
push(u, image, 500)
u.end(arm=False)
check("sink test transfer verifies the stream hash", not u.active)
u = ota.Updater()
u.begin(len(image), sha, test=True)
push(u, image, 500)
expect_err("sink transfer cannot be armed", u.end, "NOOTA")
u = ota.Updater()
u.begin(len(image), sha, test=True)
push(u, bytes(b ^ 1 if i == 7 else b for i, b in enumerate(image)), 500)
expect_err("sink transfer detects corruption", lambda: u.end(arm=False), "HASH")

# no OTA slots: esp32 is not importable here, so begin() without a partition fails cleanly
u = ota.Updater()
expect_err("no idle slot (single-app layout)", lambda: u.begin(100, sha), "NOOTA")

print("\nOTA host test: %s" % ("PASS" if not fails else "FAIL (%d)" % fails))
sys.exit(1 if fails else 0)
