"""SDI-12 master driver over UART (1200 baud, 7E1, half-duplex, single data line).

Protocol notes:
- Break: line spacing >= 12 ms, then marking >= 8.33 ms, before each command
- Commands: <addr><cmd>!  e.g. "?!", "0I!", "0M!", "0D0!"
- Response terminates with <CR><LF>
- Sensor responds within 15 ms; measurement time given in response to M command
- Direction/inversion handling depends on the board's interface circuit
"""
import time
from machine import UART, Pin


class SDI12:
    def __init__(self, uart_id, tx, rx, dir_pin=None, inverted=False):
        # TODO: UART init: baudrate=1200, bits=7, parity=0 (even), stop=1, invert flag
        # TODO: set up direction pin if provided
        pass

    def _tx_mode(self):
        # TODO: set direction pin for transmit
        pass

    def _rx_mode(self):
        # TODO: set direction pin for receive
        pass

    def _send_break(self):
        # TODO: hold line in spacing for >= 12 ms (GPIO bit-bang or UART break), then mark >= 8.33 ms
        pass

    def command(self, cmd, timeout_ms=1000):
        """Send command (e.g. '0I!') and return the response string or None."""
        # TODO: flush RX, break, write, switch to RX, read until CRLF or timeout
        pass

    def address_query(self):
        # TODO: send "?!" -> return address char
        pass

    def identify(self, addr="0"):
        # TODO: "<addr>I!" -> parse sdi version, vendor, model, version
        pass

    def measure(self, addr="0"):
        # TODO: "<addr>M!" -> parse atttn (time, number of values), wait or wait for service request
        pass

    def read_data(self, addr="0", index=0):
        # TODO: "<addr>D<index>!" -> parse values (+/- separated floats)
        pass

    def read_measurement(self, addr="0"):
        # TODO: measure + read_data loop until all values received, return list of floats
        pass


def test(sdi):
    """Query address, identify, then run a measurement."""
    # TODO: step 1 '?!', step 2 'aI!', step 3 'aM!' + 'aD0!', print each response
    # TODO: return True if at least the address query got a valid response
    pass
