"""Single source of truth for all GPIO assignments.

Fill in from the schematic. Use None for anything not yet decided.
"""

# --- I2C (SHT40) ---
I2C_ID = 0
I2C_SDA = 5
I2C_SCL = 6
I2C_FREQ = 100_000
SHT40_ADDR = 0x44

# --- SDI-12 ---
SDI12_UART_ID = 1
SDI12_TX = 44
SDI12_RX = 43
SDI12_DIR = 42        # direction/enable pin, None if not used
SDI12_INVERTED = False  # True if hardware inverts the line
NEN_12V = 42          # enable pin for 12V, None if not used

# --- Sharp memory LCD (SPI) ---
LCD_SPI_ID = 2
LCD_SCK = 18
LCD_MOSI = 17
LCD_CS = 16           # active HIGH
LCD_DISP = 7         # display on/off
LCD_EXTCOMIN = 15     # VCOM toggle input, None if using software toggle
LCD_WIDTH = 400
LCD_HEIGHT = 240

# --- Backlight ---
BACKLIGHT = 8
BACKLIGHT_PWM_FREQ = 1000

BACKUP_BACKLIGHT = 38

# --- Keypad ---
KEYPAD_UP = 9
KEYPAD_SELECT = 10
KEYPAD_DOWN = 11
KEYPAD_BACKLIGHT = 12
KEYPAD_LED = 13
