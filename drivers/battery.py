"""Battery voltage through a resistor divider on an ADC pin.

Hardware: 2 x 470k in series across the battery, ADC pin at the midpoint
(ratio 2). The divider has a high source impedance (~235k), so the ADC
sampling capacitor settles slowly: one throwaway read, then an average.
The divider draws ~4.5 uA at 4.2 V, which is why it is left connected.
"""
from machine import ADC, Pin


class Battery:
    def __init__(self, pin, ratio=2.0, samples=64):
        self._adc = ADC(Pin(pin), atten=ADC.ATTN_11DB)   # ~0-3.1 V at the pin
        self._ratio = ratio
        self._samples = samples

    def voltage(self):
        """Battery voltage in volts (calibrated read_uv, averaged)."""
        adc = self._adc
        adc.read_uv()                   # throwaway read to settle the S&H cap
        total = 0
        for _ in range(self._samples):
            total += adc.read_uv()
        return total / self._samples / 1_000_000 * self._ratio


def test(bat=None):
    """Read the battery voltage a few times; passes if it is plausible
    (1.5-6.0 V) and steady (spread under 0.1 V).

    Compare the printed voltage with a multimeter across the battery.
    """
    ok = True
    try:
        if bat is None:
            import pinmap
            bat = Battery(pinmap.BATTERY_ADC, pinmap.BATTERY_DIVIDER)
        vs = [bat.voltage() for _ in range(5)]
        print("battery voltages:", ["%.3f" % v for v in vs])
        mean = sum(vs) / len(vs)
        plausible = 1.5 <= mean <= 6.0
        steady = max(vs) - min(vs) < 0.1
        print("[%s] plausible: %.3f V" % ("PASS" if plausible else "FAIL", mean))
        print("[%s] steady: spread %.3f V" % ("PASS" if steady else "FAIL", max(vs) - min(vs)))
        ok = plausible and steady
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    print("[%s] battery" % ("PASS" if ok else "FAIL"))
    return ok
