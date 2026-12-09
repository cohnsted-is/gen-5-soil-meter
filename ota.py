"""Over-the-air firmware update: write a new MicroPython image into the idle app slot.

The board needs a two-slot partition table (ota_0 / ota_1 + otadata, see
build/partitions-16MiB-ota.csv and docs/ota.md); a stock build has a single
"factory" slot and begin() answers NOOTA.

Flow (BEGIN / END / ABORT are the {OTA, ...} text commands handled in main.py):
    begin(size, sha256)   pick the idle slot, check the image fits
    feed(frames)          image data from the binary BLE data characteristic (see below);
                          returns an ack frame when one is due
    end()                 flush, read the slot back and check its SHA-256, then set_boot();
                          the caller resets the board
    abort()               forget a half-written update (the running slot is never touched)
The running firmware is never modified, so a failed or interrupted update leaves it intact.

Data frames (phone -> board, write-without-response on the OTA data characteristic):
    u32 LE offset of the first data byte | u16 LE length | data      (several frames may be joined)
The phone may have a window (~16 KB) of data in flight. The board answers on the ack
characteristic (notify), 5 bytes: u8 status | u32 LE value
    ACK_OK  (0)  value = bytes stored so far; sent about every ACK_EVERY bytes and at the end
    ACK_GAP (1)  value = the offset the board expects (a frame was lost): resend from there
    ACK_ERR (2)  value = index into ERRORS; the update is aborted
Data the board already has (a resend after a lost ack) is ignored and answered with an ACK_OK.

After the first boot of a new image the firmware must call mark_valid(); until then
the bootloader rolls back to the old image on the next reset (a crash, power loss,
or a deep sleep wake-up, which restarts the firmware).
Errors are OTAError whose text is the {ERR, <code>} code.
"""
import binascii
import hashlib
import struct

try:
    import esp32
except ImportError:         # host-side tests inject a fake partition instead
    esp32 = None

BLOCK = 4096                # flash erase/write unit of esp32.Partition
HDR = 6                     # data frame header: u32 offset, u16 length
ACK_EVERY = 4096            # bytes between acks (the phone's window should be a few times this)
ACK_OK, ACK_GAP, ACK_ERR = 0, 1, 2
ERRORS = ("VALUE", "NOOTA", "SIZE", "STATE", "OFFSET", "HASH")


class OTAError(Exception):
    """str(e) is the error code sent to the phone: one of ERRORS."""


def mark_valid():
    """Tell the bootloader this image works (cancels the rollback). Safe to call
    on every boot; returns False if rollback is not enabled / not supported."""
    try:
        esp32.Partition.mark_app_valid_cancel_rollback()
        return True
    except Exception:
        return False


class Updater:
    def __init__(self, partition=None):
        self._injected = partition      # tests only
        self.active = False
        self.size = 0
        self.written = 0

    def begin(self, size, sha256_hex, test=False):
        """test=True: a transfer test. Without an idle slot (stock single-app build) the data
        is only received and hashed, nothing is written to flash; end() cannot arm it."""
        if size <= 0:
            raise OTAError("VALUE")
        want = sha256_hex.lower()
        if len(want) != 64 or any(c not in "0123456789abcdef" for c in want):
            raise OTAError("VALUE")
        part = self._injected
        self._sink = False
        if part is None:
            try:
                part = esp32.Partition(esp32.Partition.RUNNING).get_next_update()
            except Exception:
                if not test:
                    raise OTAError("NOOTA")     # single-slot layout: no idle slot to write
                self._sink = True
                self._hash = hashlib.sha256()
        if not self._sink and size > part.info()[3]:
            raise OTAError("SIZE")
        self._part = part
        self._want = want
        self._buf = bytearray(BLOCK)
        self._fill = 0
        self._block = 0
        self._acked = 0
        self._gap = False
        self.size = size
        self.written = 0
        self.active = True

    def write(self, offset, data):
        """Append data at offset. Returns False if it was already stored (a resend)."""
        if not self.active:
            raise OTAError("STATE")
        n = len(data)
        if offset + n <= self.written:
            return False                        # old data again (lost ack): ignore
        if offset > self.written:
            raise OTAError("OFFSET")            # a gap: something was lost
        mv = memoryview(data)
        if offset < self.written:               # overlaps what we have: keep only the new part
            mv = mv[self.written - offset:]
            n = len(mv)
        if self.written + n > self.size:
            raise OTAError("SIZE")
        if self._sink:
            self._hash.update(mv)
            self.written += n
            return True
        i = 0
        while i < n:
            k = min(BLOCK - self._fill, n - i)
            self._buf[self._fill:self._fill + k] = mv[i:i + k]
            self._fill += k
            i += k
            if self._fill == BLOCK:
                self._flush()
        self.written += n
        return True

    def _flush(self):
        self._part.writeblocks(self._block, self._buf)     # erases the block first
        self._block += 1
        self._fill = 0

    def feed(self, data):
        """Process one or more data frames. Returns an ack frame (5 bytes) when one is
        due, else None. A fatal error aborts the update and returns an ACK_ERR frame."""
        mv = memoryview(data)
        i = 0
        total = len(data)
        ack = None
        stale = False
        while i + HDR <= total:
            offset, n = struct.unpack_from("<IH", data, i)
            i += HDR
            if i + n > total:
                break                           # truncated frame: ignore the rest
            try:
                if self.write(offset, mv[i:i + n]):
                    self._gap = False
                else:
                    stale = True
            except OTAError as e:
                code = str(e)
                if code == "OFFSET":
                    if not self._gap:           # one GAP per hole, not one per frame
                        self._gap = True
                        ack = struct.pack("<BI", ACK_GAP, self.written)
                else:
                    self.active = False
                    return struct.pack("<BI", ACK_ERR, ERRORS.index(code))
            i += n
        if ack is None and self.active and (
                stale or self.written - self._acked >= ACK_EVERY
                or (self.written == self.size and self._acked != self.written)):
            ack = struct.pack("<BI", ACK_OK, self.written)
        if ack is not None:
            self._acked = self.written
        return ack

    def end(self, arm=True):
        """Finish and arm the new image. Raises OTAError if anything is off.
        arm=False only verifies what was stored (transfer test): the boot slot is not changed."""
        if not self.active:
            raise OTAError("STATE")
        if self.written != self.size:
            raise OTAError("SIZE")
        if self._sink:                          # transfer test without a slot: stream hash only
            self.active = False
            if not arm:
                if binascii.hexlify(self._hash.digest()).decode() != self._want:
                    raise OTAError("HASH")
                return
            raise OTAError("NOOTA")
        if self._fill:
            self._buf[self._fill:] = b"\xff" * (BLOCK - self._fill)
            self._flush()
        # read it back from flash: what counts is what is stored, not what was sent
        h = hashlib.sha256()
        buf = bytearray(BLOCK)
        mv = memoryview(buf)
        left = self.size
        blk = 0
        while left > 0:
            self._part.readblocks(blk, buf)
            k = min(BLOCK, left)
            h.update(mv[:k])
            left -= k
            blk += 1
        if binascii.hexlify(h.digest()).decode() != self._want:
            self.active = False
            raise OTAError("HASH")
        if arm:
            self._part.set_boot()
        self.active = False

    def abort(self):
        self.active = False
