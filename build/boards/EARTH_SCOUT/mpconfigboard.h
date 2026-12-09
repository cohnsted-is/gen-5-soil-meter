// Earth Scout board: the generic ESP32-S3 board (same pins, USB, REPL) ...
#include "../ESP32_GENERIC_S3/mpconfigboard.h"

// No REPL on the UART (the generic S3 board enables it).
#undef MICROPY_HW_ENABLE_UART_REPL
#define MICROPY_HW_ENABLE_UART_REPL         (0)
