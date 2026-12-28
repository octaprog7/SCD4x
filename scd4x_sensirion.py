"""SCD4x Sensirion module"""

from collections import namedtuple
from sensor_pack_2 import bus_service
from sensor_pack_2.base_sensor import IBaseSensorEx, Iterator, DeviceEx
from sensor_pack_2 import base_sensor
from sensor_pack_2.crc_mod import crc8
from micropython import const
import micropython
import struct
import time

#
_str_h = "h"
_str_H = "H"

_CRC8_POLYNOMIAL = const(0x31)               # Полином
_CRC8_INIT = const(0xFF)                     # Начальное значение CRC

# коды команды
_CMD_SAVE_CONFIG = const(0x3615)
_CMD_GET_ID = const(0x3682)
_CMD_PERFORM_FACTORY_RESET = const(0x3632)
_CMD_EXEC_SELF_TEST = const(0x3639)
_CMD_REINIT = const(0x3646)
_CMD_SET_TEMP_OFFS = const(0x241D)
_CMD_GET_TEMP_OFFS = const(0x2318)
_CMD_SET_ALTITUDE = const(0x2427)
_CMD_GET_ALTITUDE = const(0x2322)
_CMD_SET_AMB_PRESS = const(0xE000)
_CMD_FORCE_RECALIBRATION = const(0x362F)
_CMD_IS_AUTO_CALIBRATION = const(0x2313)
_CMD_SET_AUTO_CALIBRATION = const(0x2416)
_CMD_START_LP_PERIODIC_MEAS = const(0x21AC)
_CMD_START_PERIODIC_MEAS = const(0x21B1)
_CMD_STOP_PERIODIC_MEAS = const(0x3F86)
_CMD_READ_MEAS = const(0xEC05)
_CMD_GET_DATA_READY_STATUS = const(0xE4B8)
_CMD_WAKE_UP = const(0x36F6)
_CMD_POWER_DOWN = const(0x36E0)
_CMD_MEAS_SINGLE_SHOT_RHT_ONLY = const(0x2196)
_CMD_MEAS_SINGLE_SHOT = const(0x219D)
_CMD_GET_SENSOR_VARIANT = const(0x202F)
# новые команды, могут пригодиться
_CMD_SET_ASC_INITIAL_PERIOD = const(0x2445)
_CMD_GET_ASC_INITIAL_PERIOD = const(0x2340)
_CMD_SET_ASC_STANDARD_PERIOD = const(0x244E)
_CMD_GET_ASC_STANDARD_PERIOD = const(0x234B)
#
_TEMP_OFFSET = const(-45)  # Смещение температурной шкалы [°C]
_TEMP_SCALE = 175 / (1 << 16)  # Коэффициент масштабирования: 175 / 65536 ≈ 0.002670288
_TEMP_SCALE_RECIPROCAL = (1 << 16) / 175  # Коэффициент масштабирования: 65536 / 175
_RH_SCALE = 100 / (1 << 16)  # Коэффициент масштабирования: 100 / 65536 ≈ 0.001525879
# размеры буферов
_BUF_SIZE_CMD = 3  # состояние, настройки
_BUF_SIZE_DATA = 9  # данные измерений

def _calc_crc(sequence) -> int:
    """Обертка для короткого вызова."""
    return crc8(sequence, polynomial=_CRC8_POLYNOMIAL, init_value=_CRC8_INIT)


serial_number_scd4x = namedtuple("serial_number_scd4x", "word_0 word_1 word_2")
measured_values_scd4x = namedtuple("measured_values_scd4x", "CO2 T RH")

def _to_bytes(value: int, length: int, signed: bool = False) -> bytes:
    """Конвертирует целое число в байты (Big-Endian)."""
    if 2 == length:
        fmt = '>h' if signed else '>H'  # > = big-endian, h = signed short, H = unsigned short
        return struct.pack(fmt, value)
    # для других длин, если понадобятся
    return value.to_bytes(length, 'big')


class SCD4xSensirion(IBaseSensorEx, Iterator):
    """Class for work with Sensirion SCD4x sensor"""

    def __init__(self, adapter: bus_service.BusAdapter, address=0x62, check_crc: bool = True):
        """Если check_crc Истина, то каждый, принятый от датчика пакет данных, проверяется на правильность путем
        расчета контрольной суммы.
        Если this_is_scd41 == True, то будут доступны методы для SCD41, иначе будут доступны методы ОБЩИЕ для SCD40/41!"""
        self._connection = DeviceEx(adapter=adapter, address=address, big_byte_order=True)
        self._buf_3 = bytearray(3)
        self._buf_9 = bytearray(9)
        self.check_crc = check_crc
        # power mode
        self._low_power_mode = False
        # measurement mode (single shot, continuous)
        self._single_shot_mode = False
        self._continuous_mode = False
        self._rht_only = False
        # self._isSCD41 = this_is_scd41
        # сохраняю, чтобы не вызывать 125 раз
        self.byte_order = self._connection._get_byteorder_as_str()
        # хранит результат выполнения метода get_variant()
        self._variant : int | None = None
        # Процедура для получения 'варианта' датчика на шине
        # 1. Пробуждение
        self._send_command(_CMD_WAKE_UP, None, 30, ignore_nack=True)
        # 2. Остановка периодических измерений
        self._send_command(_CMD_STOP_PERIODIC_MEAS, None, 500, ignore_nack=True)
        # 3. Программный сброс
        self.reinit()
        # 4. Получаю вариант датчика (0: SCD40, 1: SCD41, 5: SCD43)
        self._variant = self.get_variant()
        # флаг поддержки режимов Single Shot и Power Down (SCD41/SCD43)
        self._isSCD41 = 0 != self._variant

    def _get_local_buf(self, bytes_for_read: int) -> None | bytearray:
        """возвращает локальный буфер для операции чтения"""
        if bytes_for_read not in (0, _BUF_SIZE_CMD, _BUF_SIZE_DATA):
            raise ValueError(f"Invalid value for bytes_for_read: {bytes_for_read}")
        if not bytes_for_read:
            return None
        if _BUF_SIZE_CMD == bytes_for_read:
            return self._buf_3
        return self._buf_9

    def _send_command(self, cmd: int, value: bytes | None,
                      wait_time: int = 0, bytes_for_read: int = 0,
                      crc_index: range | tuple[int, ...] = None,
                      value_index: tuple[range, ...] = None,
                      ignore_nack: bool = False) -> bytes | None:
        """Передает команду датчику по шине.
        cmd - код команды.
        value - последовательность, передаваемая после кода команды.
        wait_time - время в мс. которое нужно подождать для обработки команды датчиком.
        bytes_for_read - количество байт в ответе датчика, если не 0, то будет считан ответ,
        проверена CRC (зависит от self.check_crc) и этот ответ будет возвращен как результат.
        crc_index_range - индексы crc в последовательности.
        value_index_ranges- кортеж индексов (range) данных значений в
        последовательности. (range(3), range(4,6), range(7,9))"""
        _conn = self._connection
        raw_cmd = _to_bytes(cmd, 2)
        raw_out = raw_cmd
        if value:
            raw_out += value    # добавляю value и его crc
            raw_out += _to_bytes(_calc_crc(value), length=1)     # crc считается только для данных!
        # выдача на шину
        try:
            _conn.write(raw_out)
        except OSError:
            if not ignore_nack:
                raise
        if wait_time:
            time.sleep_ms(wait_time)   # ожидание
        if not bytes_for_read:
            return None
        b = self._get_local_buf(bytes_for_read)
        # читаю с шины в буфер
        _conn.read_to_buf(buf=b)
        base_sensor.check_value(len(b), (bytes_for_read,),
                                f"Invalid buffer length for cmd: {cmd}. Received {len(b)} out of {bytes_for_read}")
        if self.check_crc:
            crc_from_buf = [b[i] for i in crc_index]  # build list of CRC from buf
            calculated_crc = [_calc_crc(b[rng.start:rng.stop]) for rng in value_index]
            if crc_from_buf != calculated_crc:
                raise ValueError(f"Invalid CRC! Calculated{calculated_crc}. From buffer {crc_from_buf}")
        return b    # возврат bytearray со считанными данными

    # Advanced features
    def save_config(self):
        """Настройки конфигурации, такие как смещение температуры, высота расположения датчика над уровнем моря
        по умолчанию сохраняются только в энергозависимой памяти (ОЗУ) и будут потеряны после выключения и включения
        питания. Метод сохраняет текущую конфигурацию в EEPROM SCD4x, сохраняя ее при отключении питания.
        Чтобы избежать ненужного износа EEPROM, метод следует вызывать только в том случае, если это необходимо(!) и
        если были внесены фактические изменения в конфигурацию. EEPROM гарантированно выдерживает не менее 2000
        циклов записи до отказа(!)."""
        cmd = _CMD_SAVE_CONFIG
        self._send_command(cmd, None, 800)

    def get_id(self) -> serial_number_scd4x:
        """Возвращает 3 слова уникального серийного номера, которые могут быть использованы для
        идентификации чипа и проверки наличия датчика."""
        # создатели датчика 'обрадовали'. вместо подсчета одного байта CRC на 6 байт (3 двухбайтных слова)
        # они считают CRC для каждого из 3-х двухбайтных слов!
        cmd = _CMD_GET_ID
        b = self._send_command(cmd, None, 1, bytes_for_read=9,
                               crc_index=range(2, 9, 3), value_index=(range(2), range(3, 5), range(6, 8)))
        _gen = ((b[i] << 8) | b[i+1] for i in range(0, 9, 3))
        return serial_number_scd4x(word_0=next(_gen), word_1=next(_gen), word_2=next(_gen))

    def soft_reset(self):
        """Псевдоним для reinit()."""
        self.reinit()

    def perform_factory_reset(self):
        """Сбрасывает все пользовательские настройки в EEPROM к заводским и стирает историю алгоритмов калибровки (ASC/FRC).
        Внимание: количество циклов перезаписи внутренней EEPROM датчика ограничено (минимум 2000 циклов).
        Используйте только при крайней необходимости! Время выполнения: 1200 мс!"""
        self._send_command(_CMD_PERFORM_FACTORY_RESET, None, 1200)

    def exec_self_test(self) -> bool:
        """Этот метод можно использовать в качестве конечного теста для проверки работоспособности датчика и
        проверки подачи питания на датчик. Возвращает Истина, когда тест пройден успешно."""
        cmd = _CMD_EXEC_SELF_TEST
        length = 3
        b = self._send_command(cmd, None, wait_time=10_000,     # да, ждать 10 секунд! yes, wait 10 seconds!
                               bytes_for_read=length, crc_index=range(2, 3), value_index=(range(2),))
        res = self._connection.unpack(_str_H, b)[0]
        return 0 == res

    def reinit(self) -> None:
        """Команда reinit повторно инициализирует датчик, загружая пользовательские настройки из EEPROM.
        Перед отправкой команды reinit необходимо выполнить метод stop_measurement. Если команда reinit не вызывает
        желаемой повторной инициализации, к SCD4x следует применить цикл включения и выключения питания."""
        cmd = _CMD_REINIT
        self._send_command(cmd, None, 30)

    # On-chip output signal compensation
    def set_temperature_offset(self, offset: float):    # вызов нужно делать только в IDLE режиме датчика!
        """Смещение температуры не влияет на точность измерения CO2. Правильная установка смещения температуры SCD4x
        внутри пользовательского устройства позволяет пользователю использовать выходные сигналы RH и T. Обратите
        внимание, что смещение температуры может зависеть от различных факторов, таких как режим измерения SCD4x,
        самонагрев близких компонентов, температура окружающей среды и расход воздуха. Таким образом, смещение
        температуры SCD4x должно определяться внутри пользовательского устройства в типичных условиях его работы
        (включая режим работы, который будет использоваться в приложении) и при тепловом равновесии. По умолчанию
        смещение температуры установлено в 4°C.

        𝑇 𝑜𝑓𝑓𝑠𝑒𝑡_𝑎𝑐𝑡𝑢𝑎𝑙 = 𝑇 𝑆𝐶𝐷40 − 𝑇 𝑅𝑒𝑓𝑒𝑟𝑒𝑛𝑐𝑒 + 𝑇 𝑜𝑓𝑓𝑠𝑒𝑡_ 𝑝𝑟𝑒𝑣𝑖𝑜𝑢𝑠"""
        cmd = _CMD_SET_TEMP_OFFS
        offset_raw = _to_bytes(int(_TEMP_SCALE_RECIPROCAL * offset), 2)
        self._send_command(cmd, offset_raw, 1)

    def get_temperature_offset(self) -> float:
        """Метод нужно вызывать только в IDLE режиме датчика!"""
        cmd = _CMD_GET_TEMP_OFFS
        b = self._send_command(cmd, None, wait_time=1, bytes_for_read=3, crc_index=range(2, 3), value_index=(range(2),))
        temp_offs = self._connection.unpack(_str_H, b)[0]
        return _TEMP_SCALE * temp_offs

    def set_altitude(self, masl: int):  # вызов нужно делать только в IDLE режиме датчика!
        """Чтение и запись высоты датчика должны выполняться, когда SCD4x находится в режиме ожидания.
        Как правило, высота датчика устанавливается один раз после установки устройства. Чтобы сохранить настройку
        в EEPROM, необходимо выполнить метод save_config. По умолчанию высота датчика установлена в
        0 метров над уровнем моря (masl)."""
        cmd = _CMD_SET_ALTITUDE
        masl_raw = _to_bytes(masl, 2)
        self._send_command(cmd, masl_raw, 1)

    def get_altitude(self) -> int:
        """Метод нужно вызывать только в IDLE режиме датчика!"""
        cmd = _CMD_GET_ALTITUDE
        b = self._send_command(cmd, None, wait_time=1, bytes_for_read=3, crc_index=range(2, 3), value_index=(range(2),))
        return self._connection.unpack(_str_H, b)[0]

    def set_ambient_pressure(self, pressure: float):
        """Метод может быть вызван во время периодических измерений, чтобы включить непрерывную компенсацию давления.
        Обратите внимание, что установка давления окружающей среды с помощью set_ambient_pressure отменяет любую
        компенсацию давления, основанную на ранее установленной высоте датчика. Использование этой команды настоятельно
        рекомендуется для приложений со значительными изменениями давления окружающей среды,
        чтобы обеспечить точность датчика.
        pressure - должна содержать давление в Паскалях!"""
        cmd = _CMD_SET_AMB_PRESS
        press_raw = _to_bytes(int(pressure // 100), 2)     # Pascal // 100
        self._send_command(cmd, press_raw, 1)

    # Field calibration
    def force_recalibration(self, target_co2_concentration: int) -> int:
        """Прочитайте раздел '3.7.1 Выполнение_принудительной_перекалибровки'. целевая_концентрация_CO2 [ppm CO2]"""
        base_sensor.check_value(target_co2_concentration, range(2**16),
                                f"Invalid target CO2 concentration: {target_co2_concentration} ppm")
        cmd = _CMD_FORCE_RECALIBRATION
        target_raw = _to_bytes(target_co2_concentration, 2)
        b = self._send_command(cmd, target_raw, 400, 3, crc_index=range(2, 3), value_index=(range(2),))
        raw_val = self._connection.unpack(_str_H, b)[0]
        if 0xFFFF == raw_val:
            raise RuntimeError("Forced recalibration (FRC) failed!")
        return raw_val - 0x8000

    def is_auto_calibration(self) -> bool:
        """Пожалуйста, прочтите '3.7.3 get_automatic_self_calibration_enabled'"""
        cmd = _CMD_IS_AUTO_CALIBRATION
        b = self._send_command(cmd, None, 1, 3, crc_index=range(2, 3), value_index=(range(2),))
        return 0 != self._connection.unpack(_str_H, b)[0]

    def set_auto_calibration(self, value: bool):
        """Пожалуйста, прочтите '3.7.2 set_automatic_self_calibration_enabled'"""
        cmd = _CMD_SET_AUTO_CALIBRATION
        value_raw = _to_bytes(int(value), length=2)
        self._send_command(cmd, value_raw, wait_time=1)

    def start_measurement(self, start: bool, single_shot: bool = False, rht_only: bool = False):
        """Используется для запуска или остановки периодических измерений.
        single_shot = False. rht_only не используется!
        А также для запуска ОДНОКРАТНОГО измерения. single_shot = True. rht_only используется!
        Если rht_only == True то датчик не вычисляет CO2 и оно будет равно нулю! Смотри метод get_meas_data()
        start используется только при False == single_shot (periodic mode)"""
        if single_shot:
            return self._single_shot_meas(rht_only)
        return self._periodic_measurement(start)

    # Basic Commands
    def _periodic_measurement(self, start: bool):
        """Запуск периодических измерений. В режиме низкого энергопотребления интервал обновления сигнала составляет приблизительно 30 секунд.
        В режиме нормального энергопотребления интервал обновления сигнала составляет приблизительно 5 секунд.
        Если start == True, измерение начинается, в противном случае останавливается.
        Для чтения результатов используйте метод get_meas_data."""
        wt = 0
        if start:
            cmd = _CMD_START_LP_PERIODIC_MEAS if self._low_power_mode else _CMD_START_PERIODIC_MEAS
        else:   # stop periodic measurement
            cmd = _CMD_STOP_PERIODIC_MEAS
            wt = 500
        self._send_command(cmd, None, wt)
        self._continuous_mode = start
        self._single_shot_mode = False
        self._rht_only = False

    def get_measurement_value(self, value_index: int = 0) -> None | measured_values_scd4x:
        """Чтение выходных данных датчика. Данные измерения могут быть считаны только один раз за интервал
        обновления сигнала, так как буфер очищается при считывании. Смотри get_conversion_cycle_time()!"""
        cmd = _CMD_READ_MEAS
        val_index = (range(2), range(3, 5), range(6, 8))
        b = self._send_command(cmd, None, 1, bytes_for_read=9,
                               crc_index=range(2, 9, 3), value_index=val_index)
        words = [self._connection.unpack(_str_H, b[val_rng.start:val_rng.stop])[0] for val_rng in val_index]
        co2_ppm = 0 if self._rht_only else words[0]
        #       CO2 [ppm]           T, Celsius              Relative Humidity, %
        return measured_values_scd4x(CO2=co2_ppm, T=_TEMP_OFFSET + _TEMP_SCALE * words[1], RH=_RH_SCALE * words[2])

    def get_data_status(self, raw: bool = True) -> bool:
        """Возвращает Истина, когда данные готовы для считывания."""
        cmd = _CMD_GET_DATA_READY_STATUS
        b = self._send_command(cmd, None, 1, 3, crc_index=range(2, 3), value_index=(range(2),))
        result = 0 != (self._connection.unpack(fmt_char=_str_H, source=b)[0] & 0x7FF)
        return result

    @micropython.native
    def get_conversion_cycle_time(self) -> int:
        """Возвращает время преобразования данных датчиком в зависимости от его настроек. мс."""
        if self.is_single_shot_mode() and self.is_rht_only():
            return 50
        return 5000

    # SCD41 only
    def set_power(self, value: bool):
        """Пожалуйста, прочтите '3.10.3 выключение питания' и '3.10.4                                                                                                                                                                                                                                                                    пробуждение'"""
        if not self._isSCD41:
            return
        cmd = _CMD_WAKE_UP if value else _CMD_POWER_DOWN
        wt = 30 if value else 1
        self._send_command(cmd, None, wt, ignore_nack=value)

    def _single_shot_meas(self, rht_only: bool = False):
        """Только для SCD41. Однократное измерение!
        Запускает измерение температуры и относительной влажности!
        После вызова этого метода, результаты будут готовы примерно через 5 секунд!
        Для чтения результатов используйте метод get_meas_data. Содержание CO2 будет равно нулю, если true == rht_only!
        Пожалуйста, прочтите '3.10 Low power single shot (SCD41)'"""
        if not self._isSCD41:
            return
        cmd = _CMD_MEAS_SINGLE_SHOT_RHT_ONLY if rht_only else _CMD_MEAS_SINGLE_SHOT
        self._send_command(cmd, None, 0)
        self._continuous_mode = False
        self._single_shot_mode = True
        self._rht_only = rht_only

    def get_variant(self) -> int:
        """Возвращает код, по которому можно определить вариант датчика на шине I2C.
        Время выполнения команды: 1 мс;
        Ответ датчика: 3 байта (2 байта данных(биты 15..12) + 1 байт CRC);
        Команда выполниться если датчик находится в режиме ожидания/idle, иначе датчик на неё не ответит!
        Значение    Датчик      Single-Shot     Точность
        0           SCD40       нет             -
        1           SDC41       да              улучшенная
        5           SCD43       да              высокая"""
        cmd = _CMD_GET_SENSOR_VARIANT
        b = self._send_command(cmd, None, 1, 3, crc_index=range(2, 3), value_index=(range(2),))
        variant = (self._connection.unpack(fmt_char=_str_H, source=b)[0]) >> 12
        return variant


    def set_asc_initial_period(self, hours: int) -> None:
        """Для SCD41/SCD43. Вызывать в режиме IDLE!
        Устанавливает начальный период до первой коррекции автокалибровки(ASC) [часы] (по умолчанию 44 часа).
        Значение должно быть кратно 4 (0 - немедленная коррекция). Для сохранения в EEPROM вызовите save_config()."""
        if not self._isSCD41:
            return
        if hours < 0 or (hours % 4) != 0:
            raise ValueError(f"ASC initial period must be a multiple of 4 hours, got: {hours}")
        raw_val = _to_bytes(hours, 2)
        self._send_command(_CMD_SET_ASC_INITIAL_PERIOD, raw_val, wait_time=1)

    def get_asc_initial_period(self) -> int | None:
        """Для SCD41/SCD43! Вызывать в режиме IDLE!
        Возвращает начальный период коррекции автокалибровки(ASC) [часы]."""
        if not self._isSCD41:
            return None
        b = self._send_command(_CMD_GET_ASC_INITIAL_PERIOD, None, wait_time=1,
                               bytes_for_read=3, crc_index=range(2, 3), value_index=(range(2),))
        return self._connection.unpack(_str_H, b)[0]

    def set_asc_standard_period(self, hours: int) -> None:
        """Для SCD41/SCD43! Вызывать в режиме IDLE!
        Устанавливает период между коррекциями автокалибровки(ASC) [часы] (по умолчанию 156 часов).
        Значение должно быть кратно 4. Для сохранения в EEPROM вызовите save_config()."""
        if not self._isSCD41:
            return
        if hours <= 0 or (hours % 4) != 0:
            raise ValueError(f"ASC standard period must be a positive multiple of 4 hours, got: {hours}")
        raw_val = _to_bytes(hours, 2)
        self._send_command(_CMD_SET_ASC_STANDARD_PERIOD, raw_val, wait_time=1)

    def get_asc_standard_period(self) -> int | None:
        """Для SCD41/SCD43! Вызывать в режиме IDLE!
        Возвращает период коррекции автокалибровки(ASC) [часы]."""
        if not self._isSCD41:
            return None
        b = self._send_command(_CMD_GET_ASC_STANDARD_PERIOD, None, wait_time=1,
                               bytes_for_read=3, crc_index=range(2, 3), value_index=(range(2),))
        return self._connection.unpack(_str_H, b)[0]


    def is_single_shot_mode(self) -> bool:
        """Возвращает Истина, если установлен режим однократных измерений."""
        return self._single_shot_mode

    def is_continuously_mode(self) -> bool:
        """Возвращает Истина, если установлен режим автоматических периодических измерений."""
        return self._continuous_mode and not self.is_single_shot_mode()

    def is_rht_only(self) -> bool:
        """Возвращает Истина, если установлен режим измерения только относительной влажности и температуры."""
        return self._rht_only

    # Iterator
    def __iter__(self):
        return self

    def __next__(self) -> None | measured_values_scd4x:
        if self.is_single_shot_mode():
            return None
        if self.is_continuously_mode() and self.get_data_status():
            return self.get_measurement_value(0)
        return None
