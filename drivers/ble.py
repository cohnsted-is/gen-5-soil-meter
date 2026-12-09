"""BLE text-command link using the Nordic UART Service (NUS).

The phone writes commands of the form {CMD} to the RX characteristic; the
device answers with notifications on the TX characteristic, e.g. {OK, 3.500V}.

The IRQ handler only collects bytes and tracks the connection; commands are
parsed and answered from the main loop (read_command / send), never inside
the interrupt.

Advertising starts at once and restarts after every disconnect.
"""
import bluetooth
import machine

_IRQ_CENTRAL_CONNECT = 1
_IRQ_CENTRAL_DISCONNECT = 2
_IRQ_GATTS_WRITE = 3
_IRQ_MTU_EXCHANGED = 21

_FLAG_WRITE = 0x0008
_FLAG_WRITE_NO_RESPONSE = 0x0004
_FLAG_NOTIFY = 0x0010

_NUS_UUID = bluetooth.UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
_NUS_TX = (bluetooth.UUID("6E400003-B5A3-F393-E0A9-E50E24DCCA9E"), _FLAG_NOTIFY)
_NUS_RX = (bluetooth.UUID("6E400002-B5A3-F393-E0A9-E50E24DCCA9E"),
           _FLAG_WRITE | _FLAG_WRITE_NO_RESPONSE)
_NUS_SERVICE = (_NUS_UUID, (_NUS_TX, _NUS_RX))

# OTA firmware transfer: raw binary frames in, 5-byte acks out (frame format: see ota.py)
_OTA_UUID = bluetooth.UUID("7C5B0001-6B1E-4C3E-9A52-2E5C0A7D0001")
_OTA_DATA = (bluetooth.UUID("7C5B0002-6B1E-4C3E-9A52-2E5C0A7D0001"),
             _FLAG_WRITE_NO_RESPONSE | _FLAG_WRITE)
_OTA_ACK = (bluetooth.UUID("7C5B0003-6B1E-4C3E-9A52-2E5C0A7D0001"), _FLAG_NOTIFY)
_OTA_SERVICE = (_OTA_UUID, (_OTA_DATA, _OTA_ACK))

_ADV_INTERVAL_US = 250_000      # slower advertising = less radio power
_RX_MAX = 256                   # bytes kept while waiting for a full command
_OTA_BUF = 2048                 # OTA data characteristic buffer
_OTA_QUEUE_MAX = 128            # received OTA writes waiting for the main loop (~30 KB)
_PREFERRED_MTU = 247            # larger MTU = more image bytes per packet (the phone decides)
_DEFAULT_MTU = 23               # notification payload = MTU - 3


class BLEUart:
    @staticmethod
    def with_serial(base_name):
        """base_name plus the last two bytes of the chip ID, e.g. 'Earth Scout CFC8'."""
        uid = machine.unique_id()
        return "%s %02X%02X" % (base_name, uid[-2], uid[-1])

    def __init__(self, name):
        self.name = name
        self._ble = bluetooth.BLE()
        self._ble.active(True)
        self._ble.config(gap_name=self.name)
        try:
            self._ble.config(mtu=_PREFERRED_MTU)
        except (ValueError, OSError):
            pass                                        # keep the default MTU
        self._ble.irq(self._irq)
        ((self._tx, self._rx), (self._od, self._oa)) = self._ble.gatts_register_services(
            (_NUS_SERVICE, _OTA_SERVICE))
        self._ble.gatts_set_buffer(self._rx, _RX_MAX, True)     # append mode
        self._ble.gatts_set_buffer(self._od, _OTA_BUF, True)
        self._conn = None
        self._ota_q = []                # raw OTA writes, in arrival order
        self._buf = bytearray()
        self._mtu = _DEFAULT_MTU
        # advertising data: flags + name; scan response: the NUS service UUID
        self._adv = self._adv_data(name)
        uuid = bytes(_NUS_UUID)
        self._resp = bytes((len(uuid) + 1, 0x07)) + uuid
        self._advertise()

    @staticmethod
    def _adv_data(name):
        n = name.encode()
        return b"\x02\x01\x06" + bytes((len(n) + 1, 0x09)) + n

    @property
    def connected(self):
        return self._conn is not None

    def set_name(self, name):
        """Change the advertised name. A connected phone keeps its link; the
        new name is used when advertising restarts after it disconnects."""
        self.name = name
        self._adv = self._adv_data(name)
        self._ble.config(gap_name=name)
        if self._conn is None:
            self._advertise()

    def _advertise(self):
        self._ble.gap_advertise(_ADV_INTERVAL_US, adv_data=self._adv,
                                resp_data=self._resp)

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            self._conn = data[0]
            self._buf = bytearray()
            self._ota_q = []
            self._mtu = _DEFAULT_MTU
        elif event == _IRQ_CENTRAL_DISCONNECT:
            self._conn = None
            self._advertise()
        elif event == _IRQ_GATTS_WRITE:
            if data[1] == self._od:
                if len(self._ota_q) < _OTA_QUEUE_MAX:   # a full queue drops: the phone resyncs on the GAP ack
                    self._ota_q.append(self._ble.gatts_read(self._od))
            elif data[1] == self._rx:
                chunk = self._ble.gatts_read(self._rx)
                if len(self._buf) + len(chunk) <= _RX_MAX:
                    self._buf += chunk
                else:
                    self._buf = bytearray()     # runaway input: start over
        elif event == _IRQ_MTU_EXCHANGED:
            self._mtu = data[1]

    def read_command(self):
        """Return the next complete "{...}" command as a str, or None.
        Bytes before an opening brace are discarded."""
        buf = self._buf
        start = buf.find(b"{")
        if start < 0:
            if buf:
                self._buf = bytearray()
            return None
        end = buf.find(b"}", start)
        if end < 0:
            if start:
                self._buf = buf[start:]
            return None
        cmd = bytes(buf[start:end + 1]).decode()
        self._buf = buf[end + 1:]
        return cmd

    def send(self, text):
        """Notify text to the phone (split to the MTU). False if not connected."""
        if self._conn is None:
            return False
        data = text.encode()
        step = self._mtu - 3
        try:
            for i in range(0, len(data), step):
                self._ble.gatts_notify(self._conn, self._tx, data[i:i + step])
        except OSError:
            return False
        return True

    @property
    def mtu(self):
        return self._mtu

    def read_ota(self):
        """Next raw OTA data write (bytes), or None."""
        if self._ota_q:
            return self._ota_q.pop(0)
        return None

    def send_ota_ack(self, frame):
        """Notify a 5-byte OTA ack. False if not connected or the stack is busy."""
        if self._conn is None:
            return False
        try:
            self._ble.gatts_notify(self._conn, self._oa, frame)
        except OSError:
            return False
        return True

    def deinit(self):
        self._ble.gap_advertise(None)
        self._ble.active(False)


def test(ble=None):
    """Checks the BLE stack starts and advertises. A phone connection and
    the {BAT} reply need a person with a BLE app (nRF Connect, LightBlue)."""
    ok = True
    own = ble is None
    try:
        if own:
            ble = BLEUart(BLEUart.with_serial("Earth Scout"))
        mac = ":".join("%02X" % b for b in ble._ble.config("mac")[1])
        print("[PASS] BLE active, advertising as '%s' (%s)" % (ble.name, mac))
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    finally:
        if own and ble is not None:
            ble.deinit()
    print("BLE: %s" % ("PASS" if ok else "FAIL"))
    return ok
