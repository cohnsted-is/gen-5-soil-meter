"""Over-the-air firmware update: write a new MicroPython image into the idle app slot.

The board needs a two-slot partition table (ota_0 / ota_1 + otadata, see
build/partitions-16MiB-ota.csv and docs/ota.md); a stock build has a single
"factory" slot and begin() answers NOOTA.

Flow (driven by the {OTA, ...} BLE commands in main.py):
    begin(size, sha256)   pick the idle slot, check the image fits
    write(offset, data)   sequential chunks; a repeat of the last chunk is accepted
    end()                 flush, check the SHA-256 of the stream and of what was read
                          back from flash, then set_boot(); the caller resets the board
    abort()               forget a half-written update (the running slot is never touched)
The running firmware is never modified, so a failed or interrupted update leaves it intact.

After the first boot of a new image the firmware must call mark_valid(); until then
the bootloader rolls back to the old image on the next reset (a crash, power loss,
or a deep sleep wake-up, which restarts the firmware).
Errors are OTAError whose text is the {ERR, <code>} code.
"""
import binascii
import hashlib

try:
    import esp32
except ImportError:         # host-side tests inject a fake partition instead
    esp32 = None

BLOCK = 4096                # flash erase/write unit of esp32.Partition


class OTAError(Exception):
    """str(e) is the error code sent to the phone: VALUE, NOOTA, SIZE, STATE, OFFSET, HASH, VERIFY."""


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

    def begin(self, size, sha256_hex):
        if size <= 0:
            raise OTAError("VALUE")
        want = sha256_hex.lower()
        if len(want) != 64 or any(c not in "0123456789abcdef" for c in want):
            raise OTAError("VALUE")
        part = self._injected
        if part is None:
            try:
                part = esp32.Partition(esp32.Partition.RUNNING).get_next_update()
            except Exception:
                raise OTAError("NOOTA")     # single-slot layout: no idle slot to write
        if size > part.info()[3]:
            raise OTAError("SIZE")
        self._part = part
        self._want = want
        self._hash = hashlib.sha256()
        self._buf = bytearray(BLOCK)
        self._fill = 0
        self._block = 0
        self.size = size
        self.written = 0
        self.active = True

    def write(self, offset, data):
        if not self.active:
            raise OTAError("STATE")
        n = len(data)
        if n and offset >= 0 and offset + n == self.written:
            return                              # the last chunk again (lost ack): ignore
        if offset != self.written:
            raise OTAError("OFFSET")
        if self.written + n > self.size:
            raise OTAError("SIZE")
        self._hash.update(data)
        mv = memoryview(data)
        i = 0
        while i < n:
            k = min(BLOCK - self._fill, n - i)
            self._buf[self._fill:self._fill + k] = mv[i:i + k]
            self._fill += k
            i += k
            if self._fill == BLOCK:
                self._flush()
        self.written += n

    def _flush(self):
        self._part.writeblocks(self._block, self._buf)     # erases the block first
        self._block += 1
        self._fill = 0

    def end(self):
        """Finish and arm the new image. Raises OTAError if anything is off."""
        if not self.active:
            raise OTAError("STATE")
        if self.written != self.size:
            raise OTAError("SIZE")
        if self._fill:
            self._buf[self._fill:] = b"\xff" * (BLOCK - self._fill)
            self._flush()
        if binascii.hexlify(self._hash.digest()).decode() != self._want:
            self.active = False
            raise OTAError("HASH")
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
            raise OTAError("VERIFY")
        self._part.set_boot()
        self.active = False

    def abort(self):
        self.active = False
