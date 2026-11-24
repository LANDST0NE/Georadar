#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
LOG_FILE="${SCRIPT_DIR}/autostart.log"
FAKE_VNA="/tmp/fake_vna"

# Очищаем старый лог при каждом новом старте системы, чтобы файл не разрастался
echo "[$(date '+%Y-%m-%d %H:%M:%S')] === Запуск скрипта автозапуска radar_system ===" > "${LOG_FILE}"

log_msg() {
    local msg="[$(date '+%Y-%m-%d %H:%M:%S')] $1"
    echo "${msg}"
    echo "${msg}" >> "${LOG_FILE}"
}

check_vna() {
    # 1. Тестовая заглушка без физического прибора
    if [[ -f "${FAKE_VNA}" ]]; then
        log_msg "Обнаружен тестовый файл ${FAKE_VNA}. Эмуляция векторного анализатора активна."
        return 0
    fi

    # 2. Проверка подключенного LibreVNA через sysfs (прямой поиск USB VID:PID)
    # LibreVNA использует: VID=0483 PID=564e, VID=0483 PID=4121, VID=1209 PID=4121
    if [[ -d /sys/bus/usb/devices ]]; then
        for dev in /sys/bus/usb/devices/*; do
            if [[ -f "${dev}/idVendor" && -f "${dev}/idProduct" ]]; then
                local vid pid
                vid="$(cat "${dev}/idVendor" 2>/dev/null || true)"
                pid="$(cat "${dev}/idProduct" 2>/dev/null || true)"
                if [[ ("${vid}" == "0483" && "${pid}" == "564e") || \
                      ("${vid}" == "0483" && "${pid}" == "4121") || \
                      ("${vid}" == "1209" && "${pid}" == "4121") ]]; then
                    log_msg "Векторный анализатор LibreVNA обнаружен по USB (VID=${vid}, PID=${pid})."
                    return 0
                fi
            fi
        done
    fi

    # 3. Резервная проверка через утилиту lsusb (если она установлена)
    if command -v lsusb >/dev/null 2>&1; then
        if lsusb -d 0483:564e >/dev/null 2>&1 || \
           lsusb -d 0483:4121 >/dev/null 2>&1 || \
           lsusb -d 1209:4121 >/dev/null 2>&1; then
            log_msg "Векторный анализатор LibreVNA обнаружен через lsusb."
            return 0
        fi
    fi

    return 1
}

log_msg "Начало проверки векторного анализатора..."

# Цикл ожидания прибора: опрос раз в 5 секунд с записью статуса в autostart.log
while ! check_vna; do
    log_msg "Векторный анализатор не обнаружен. Ожидание подключения (повтор через 5 сек)..."
    sleep 5
done

log_msg "Векторный анализатор готов к работе!"

# Проверяем и логируем активный driver_mode из run_config.json
ACTIVE_CONFIG="${SCRIPT_DIR}/run_config.json"
RADAR_DRIVER_MODE="unknown"
if [[ -f "${ACTIVE_CONFIG}" ]]; then
    RADAR_DRIVER_MODE=$(python3 -c '
import json, sys
try:
    with open(sys.argv[1]) as f:
        cfg = json.load(f)
    print(cfg.get("radar", {}).get("driver_mode", "unknown"))
except Exception:
    print("unknown")
' "${ACTIVE_CONFIG}" 2>/dev/null || echo "unknown")
fi

log_msg "Активный режим драйвера радара: ${RADAR_DRIVER_MODE} (профиль: ${ACTIVE_CONFIG})"
log_msg "Запуск основной программы start.sh..."

cd "${SCRIPT_DIR}"
exec "${SCRIPT_DIR}/start.sh"
