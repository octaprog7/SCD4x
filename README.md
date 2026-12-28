**English** | [Русский](README.ru.md)

# SCD4x
MicroPython module for working with Sensirion **SCD4x** (**SCD40, SCD41, SCD43**) low-power CO2, temperature, and relative humidity sensors.

## Features
* Automatic sensor variant detection (**SCD40**, **SCD41**, **SCD43**) upon initialization.
* Support for periodic (5 s / 30 s) and single-shot measurement modes (SCD41/SCD43), including RH+T only mode.
* Built-in CRC-8 checksum verification and iterator protocol support.
* Configuration of temperature offset, altitude, ambient pressure, forced recalibration (FRC), and ASC periods.

## Wiring
Supply voltage: **3.3 V or 5.0 V**. Connect your SCD4x breakout board to an ESP32, RP2040, STM32, or any other MicroPython-compatible board via I2C (default address `0x62`):
1. **VCC** -> 3.3V / 5V
2. **GND** -> GND
3. **SDA** -> I2C SDA
4. **SCL** -> I2C SCL

## Installation & Quick Start
You can install the package directly on a network-enabled board using `mip`:
```python
import mip
mip.install("github:octaprog7/SCD4x")
```

Or manually upload MicroPython firmware to your board, copy `main.py`, `scd4x_sensirion.py`, and the `sensor_pack_2` folder, then open and run `main.py` in your IDE.

## Pictures

### IDE
![IDE](https://github.com/octaprog7/SCD4x/blob/master/scd4x_ide.png)

### Breadboard
![Breadboard](https://github.com/octaprog7/SCD4x/blob/master/scd4x_board.jpg)

## Self-Heating
During periodic measurement (5-second data update interval), a noticeable increase in the measured temperature can be observed. When switching to single-shot measurement mode with an interval of 15 seconds or more, the temperature reading drops back to normal. This indicates self-heating of the sensor in continuous periodic mode.

**Recommendation:** For accurate temperature readings on SCD41/SCD43, use single-shot measurement mode with an interval of at least **15 seconds**, or configure the temperature offset (`set_temperature_offset()`).

### Self-heating chart
![Self heating](https://github.com/octaprog7/SCD4x/blob/master/self_heat.png)

## Autocalibration (ASC) Note
By default, Automatic Self-Calibration (ASC) assumes the sensor is exposed to fresh outdoor air (~400 ppm CO2) at least once a week. If your sensor operates in a closed room without regular ventilation, ASC may skew the baseline. You can read a useful discussion on this behavior [here](https://www.reddit.com/r/esp32/comments/12y0x5k/warning_about_the_sensirion_scd4041_co2_sensors/).

## Example Output
* [Data received from the sensor](/tests/main.txt)

## Credibility and Recognition
* Starred by an expert in formal verification.
* Starred by a developer specializing in programming-language tools and build utilities.
* Starred by a researcher in scientific computing and data analysis.

## Support
If you found this driver useful, please give the repository a star!
