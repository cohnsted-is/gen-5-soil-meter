
freeze("$(PORT_DIR)/modules")
include("$(MPY_DIR)/extmod/asyncio")

# Useful networking-related packages.
require("bundle-networking")

# Require some micropython-lib modules.
require("aioespnow")
require("dht")
require("ds18x20")
require("neopixel")
require("onewire")
require("umqtt.robust")
require("umqtt.simple")
require("upysh")

freeze(".", 
       (
            "main.py",
            "selftest.py",
            "pinmap.py",
            "settings.py",
            "version.py",
            "power.py",
            "ota.py",
            "datalog.py",
            "drivers/__init__.py",
            "drivers/backlight.py",
            "drivers/battery.py",
            "drivers/ble.py",
            "drivers/keypad.py",
            "drivers/sht40.py",
            "drivers/sharp_lcd.py",
            "drivers/ssd1306.py",
            "drivers/sdi12.py",
            "drivers/roboto_slab_small.py",
            "drivers/roboto_slab_large.py",
            "drivers/times_large.py",
            "drivers/times_small.py",
            "drivers/special_characters.py",
            "drivers/icons.py"
        ), 
        opt=3)