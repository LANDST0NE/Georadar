# 🛰️ radar_system — Полевой интерфейс B-Scan + Live A-Scan

> **Платформа:** Raspberry Pi 5 (Raspberry Pi OS, Wayland, Linux ARM64)  
> **Экран:** 7–10" (`800×480` / `1024×600`), полноэкранный режим (`showFullScreen()`)  
> **Стек UI:** Python 3, PyQt6, `pyqtgraph`, `numpy`, `gpiozero` (`lgpio`)  
> **Схема управления:** 3 физические тактовые кнопки (без мыши и клавиатуры) + тачскрин/мышь  
> **Актуальная ветка:** `design`

---

## 📋 Содержание

- [Аппаратные кнопки управления (GPIO)](#-аппаратные-кнопки-управления-gpio)
- [Актуальный интерфейс (800×480, B-Scan + Live A-Scan)](#-актуальный-интерфейс-800480-b-scan--live-a-scan)
- [Архитектура Live A-Scan и глубины](#-архитектура-live-a-scan-и-глубины)
- [Ветки, коммиты и восстановление](#-ветки-коммиты-и-восстановление)
- [Восстановление на Raspberry Pi 5](#-восстановление-на-raspberry-pi-5)

---

## 🔘 Аппаратные кнопки управления (GPIO)

Управление реализовано в модуле `python_app/gui/control_button.py` через класс `GpioButtonsWatcher(QObject)` на базе `gpiozero.Button`.

### Распиновка 3 физических кнопок на Raspberry Pi 5 (40-пиновая гребёнка)

Каждая кнопка подключается 2-жильным проводом к своему сигнальному контакту и отдельному пину GND (без пайки). **`GPIO 20` отключён и не используется.**

| Кнопка | GPIO (BCM) | Сигнальный пин (Pin) | Пин земли (GND) | Короткое нажатие (`< 0.8 с`) | Длинное нажатие (`≥ 0.8 с`) |
| :---: | :---: | :---: | :---: | :--- | :--- |
| **Кнопка 1** | **`GPIO 5`** | **Pin 29** | **Pin 30 (GND)** | **Старт / Стоп** сканирования | **Захват референса** (`REF`) |
| **Кнопка 2** | **`GPIO 13`** | **Pin 33** | **Pin 34 (GND)** | **Глубина +0.5 м** | **Сохранить снапшот** на диск |
| **Кнопка 3** | **`GPIO 21`** | **Pin 40** | **Pin 39 (GND)** | **Глубина −0.5 м** | **Показать/скрыть панель** (`Field View`) |

### Параметры и логика обработки нажатий

| Параметр | Значение |
| :--- | :--- |
| **Подтяжка** | `pull_up=True` (внутренний резистор к 3.3 В; срабатывание при замыкании на GND) |
| **Подавление дребезга** | `BOUNCE_TIME_S = 0.03` (30 мс) |
| **Порог долгого удержания** | `HOLD_TIME_S = 0.8` (800 мс) |

Чтобы при долгом удержании (`≥ 0.8 с`) не срабатывало одновременно короткое нажатие, в `GpioButtonsWatcher._bind_short_and_long()` используется флаг `state = {"was_held": False}`:
1. **`when_pressed`** — сбрасывает `state["was_held"] = False`.
2. **`when_held`** — через `0.8 с` удержания ставит `state["was_held"] = True` и излучает `held_signal.emit()`.
3. **`when_released`** — излучает `short_signal.emit()` **только если `not state["was_held"]`**.

### Таблица OSD-уведомлений (работают и от GPIO, и от мыши/тачскрина)

| Действие | Источник вызова | Текст OSD-баннера (`1.2 с`) |
| :--- | :--- | :--- |
| Старт сканирования | Кнопка 1 (`GPIO 5`, Pin 29) / UI `Start` | `● SCANNING` |
| Стоп сканирования | Кнопка 1 (`GPIO 5`, Pin 29) / UI `Stop` | `■ STOPPED` |
| Захват референса | Удержание Кнопки 1 (`GPIO 5`) / HUD `REF` / UI `Capture Ref` | `★ REFERENCE CAPTURED` |
| Отключение референса | Клик по плашке `REF: ON` в верхнем HUD | `REF: OFF` |
| Изменение глубины | Кнопка 2 (`GPIO 13`, Pin 33) / Кнопка 3 (`GPIO 21`, Pin 40) / SpinBox | `▲ DEPTH: X.X m` / `▼ DEPTH: X.X m` |
| Сохранение снапшота | Удержание Кнопки 2 (`GPIO 13`) / UI `Save Data` | `💾 SAVED: snapshot_YYYYMMDD_HHMMSS_mmm` |
| Панель настроек | Удержание Кнопки 3 (`GPIO 21`) / `F11` / HUD `PANEL [F11]` | `🖥 FIELD VIEW: ON` / `OFF` |

---

## ✨ Актуальный интерфейс (800×480, B-Scan + Live A-Scan)

- **Только режим B-Scan + Live A-Scan:** режим GPR, `gpr_points`, `SNR` и `TGT` убраны. Программа сразу запускается в полноэкранном Split-Screen режиме:
  - **Слева (~70%):** 2D-водопад B-Scan (`_bscan_plot`) с цветовой картой, мёртвой зоной `0–0.2 м` и пунктирным маркером пика.
  - **Справа (~30%):** осциллограмма Live A-Scan (`_bscan_ascan_plot`) текущей трассы с синхронной вертикальной осью `Range (m)` и точкой максимума.
- **Компактный верхний `FieldHudBar` (высота `36 px`):** помещается в ширину `800 px` без обрезания — статус + FPS (`● SCAN 2.3Hz` / `■ IDLE`), глубина (`DEPTH: 3.0m`), кликабельный референс (`REF: ON` / `REF: OFF`), пик (`PEAK: X.XXm`) и кнопка панели (`PANEL [F11]` / `HIDE [F11]`).
- **3-вкладочная правая панель (`280 px`):** при открытии не меняет геометрию полноэкранного окна и не имеет горизонтального скролла:
  - **`Control`** — кнопки `Actions` и `Data Actions` в 2 колонки + `Status` / `History`.
  - **`Params`** — одноколоночные настройки (`Processing`, `Storage`, `Switches`, `Preprocess`, `Radar`).
  - **`Logs`** — журнал работы на всю высоту вкладки.
- **Уникальные снапшоты:** сохранение в директорию с именем `snapshot_YYYYMMDD_HHMMSS_mmm` (до миллисекунд), исключающим конфликты и перезапись.
- **Тактический Splash Screen:** тёмная заставка при запуске на экране до готовности `AppWindow`.

---

## 📡 Архитектура Live A-Scan и глубины

- **Источник данных:** последняя обработанная трасса `sweeps[-1]` и ось глубин `depth_axis` (в метрах) из `BScanProcessor` (`bscan_plot_mixin.py`).
- **Синхронизация глубины (`0.5 – 20.0 м`):** изменение глубины кнопками (`±0.5 м`) или в настройках вызывает `_apply_bscan_depth_range()`, применяя `setYRange(0.0, max_depth_m, padding=0.0)` одновременно к `self._bscan_plot` и `self._bscan_ascan_plot` (в том числе на паузе).
- **Мёртвая зона и пик:** на оба графика наложена область `0.0–0.2 м` (`pg.LinearRegionItem`); максимум амплитуды ниже `0.2 м` отображается линией на B-Scan, линией/точкой на A-Scan и значением `PEAK` в HUD.

---

## 🌿 Ветки, коммиты и восстановление

Удалённый репозиторий (`origin`): `https://github.com/LANDST0NE/Georadar.git`

| Коммит | Ветка | Описание |
| :--- | :--- | :--- |
| **`111c919`** | `design` | Чистая кривая A-Scan (без заливки), 3-вкладочная панель `280 px` под `800×480`, единые OSD-уведомления для мыши и GPIO. |
| **`a28d6bc`** | `design` | Фикс перепривязки `_bscan_image_item` к сцене после `clear()`. |
| **`0c283f9`** | `design` | Fallback на одиночный канал `0:0` в `constraints.py` для B-Scan. |
| **`87d975a`** | `design` | Переход на B-Scan + A-Scan, 3 кнопки (GPIO 5/13/21), уникальные снапшоты, `showFullScreen()`. |
| **`f0c733c`** | `master` / `origin/working` | Классический интерфейс с 4 кнопками (`bounce_time=0.03`), `autostart.sh` и `native`-конфигами. |

```bash
# Переключиться на актуальную версию в ветке design
git checkout design
git pull origin design
```

---

## 🔧 Восстановление на Raspberry Pi 5

```bash
cd /home/callisto/Documents/radar_system
cp -n run_config.json ~/run_config.json.bak
tar -xzvf ~/old_gui_backup.tar.gz -C /home/callisto/Documents/radar_system
cp ~/run_config.json.bak /home/callisto/Documents/radar_system/run_config.json
cp ~/run_config.json.bak /home/callisto/Documents/radar_system/run_configs/run_config.json
grep '"driver_mode"' /home/callisto/Documents/radar_system/run_config.json
```

---

## 📄 Лицензия

Проект распространяется в соответствии с условиями, указанными в репозитории. Автор: [LANDST0NE](https://github.com/LANDST0NE).
