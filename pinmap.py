"""Single source of truth for all GPIO assignments.

Fill in from the schematic. Use None for anything not yet decided.
"""

# --- I2C (SHT40) ---
I2C_ID = 0
I2C_SDA = 5
I2C_SCL = 6
I2C_FREQ = 400_000    # faster OLED refresh; SHT40 and SSD1306 both support 400 kHz
SHT40_ADDR = 0x44

# --- SSD1306 OLED (same I2C bus as the SHT40) ---
OLED_ADDR = 0x3C
OLED_WIDTH = 128
OLED_HEIGHT = 64      # 64 or 32
OLED_ROTATE = True    # True if the display is mounted upside down (rotate 180)

# --- SDI-12 ---
SDI12_UART_ID = 1
SDI12_TX = 43
SDI12_RX = 44
SDI12_DIR = 42        # direction/enable pin, None if not used
SDI12_INVERTED = True   # hardware inverts the line: pin sees normal UART levels (plain UART, no invert=; break = TX pin low)
SDI12_DIR_TX_LEVEL = 0  # DIR pin level that enables transmit (0 = transmit, 1 = receive), from the previous board's code
NEN_12V = 39         # enable pin for 12V, None if not used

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

# --- Battery (3 AA, ~3.8-4.5 V) ---
BATTERY_ADC = 3       # ADC1_CH2, between two 470k resistors in series
BATTERY_DIVIDER = 2.0 # true battery voltage = ADC pin voltage * this