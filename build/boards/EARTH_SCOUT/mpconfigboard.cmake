# Earth Scout: ESP32_GENERIC_S3 with octal PSRAM (the SPIRAM_OCT variant), plus
#  - 16 MB flash with two OTA app slots (partitions-16MiB-ota.csv)
# tools/build_firmware.sh copies this folder to ports/esp32/boards/EARTH_SCOUT.
include(boards/ESP32_GENERIC_S3/mpconfigboard.cmake)
include(boards/ESP32_GENERIC_S3/mpconfigvariant_SPIRAM_OCT.cmake)

list(APPEND SDKCONFIG_DEFAULTS
    boards/EARTH_SCOUT/sdkconfig.board
)

list(APPEND MICROPY_DEF_BOARD
    MICROPY_HW_BOARD_NAME="Earth Scout"
)
