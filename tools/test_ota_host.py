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
expect_err("flash read-back mismatch", u.end, "VERIFY")
check("set_boot NOT called after a failed read-back", not p.boot_set)

# no OTA slots: esp32 is not importable here, so begin() without a partition fails cleanly
u = ota.Updater()
expect_err("no idle slot (single-app layout)", lambda: u.begin(100, sha), "NOOTA")

print("\nOTA host test: %s" % ("PASS" if not fails else "FAIL (%d)" % fails))
sys.exit(1 if fails else 0)
