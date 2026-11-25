# 🛰️ radar_system — Полевой интерфейс v2

> **Платформа:** Raspberry Pi 5 (Raspberry Pi OS, Wayland, Linux ARM64)  
> **Стек UI:** Python 3, PyQt6, `pyqtgraph`, `numpy`, `gpiozero` (`lgpio`)  
> **Схема управления:** 4 физические тактовые кнопки (без мыши и клавиатуры)  
> **Актуальная ветка / коммит:** `design` (`e23376c`)

---

## 📋 Содержание

- [Аппаратные кнопки управления (GPIO)](#-аппаратные-кнопки-управления-gpio)
- [Нововведения интерфейса v2](#-нововведения-интерфейса-v2)
- [Архитектура Live A-Scan](#-архитектура-live-a-scan)
- [Ветки, коммиты и восстановление](#-ветки-коммиты-и-восстановление)
- [Восстановление на Raspberry Pi 5](#-восстановление-на-raspberry-pi-5)

---

## 🔘 Аппаратные кнопки управления (GPIO)

Управление реализовано в модуле `control_button.py` через класс `GpioButtonsWatcher(QObject)` на базе библиотеки `gpiozero.Button`.

### Конфигурация

| Параметр | Значение |
| :--- | :--- |
| **Подтяжка** | `pull_up=True` (внутренний резистор к 3.3 В; срабатывание при замыкании на GND) |
| **Подавление дребезга** | `BOUNCE_TIME_S = 0.03` (30 мс) |
| **Порог долгого удержания** | `HOLD_TIME_S = 0.8` (800 мс) |
| **GND** | Индивидуальные пины на 40-пиновой гребёнке (без пайки и разветвителей) |

### Логика разделения короткого и долгого нажатия

В `GpioButtonsWatcher._bind_short_and_long()` используется флаг состояния `state = {"was_held": False}`:

1. **`when_pressed`** — сбрасывает `state["was_held"] = False`.
2. **`when_held`** — через `0.8 с` удержания ставит `state["was_held"] = True` и излучает `held_signal.emit()`.
3. **`when_released`** — излучает `short_signal.emit()` **только если `not state["was_held"]`**.

> **Потокобезопасность:** обратные вызовы `gpiozero` выполняются в фоновом потоке и лишь вызывают `.emit()` на `pyqtSignal`. Qt ставит слоты из `AppWindowControlButtonMixin` в очередь главного GUI-потока (`QueuedConnection`). Все события логируются в консоль и `autostart.log`.

### Сводная таблица кнопок

| Кнопка | GPIO (BCM) / Пины платы | Короткое нажатие (`< 0.8 с`) | OSD (короткое) | Длинное нажатие (`≥ 0.8 с`) | OSD (длинное) |
| :---: | :---: | :--- | :--- | :--- | :--- |
| **№ 1** | `GPIO 5`<br>Pin 29 + Pin 30 (GND) | **СТАРТ / СТОП** (`_supervisor.is_running()` → `_start_run()` / `_stop_run()`) | `● SCANNING STARTED` / `■ SCANNING STOPPED` | **Сохранить снапшот** (`_save_snapshot()`) | `💾 SNAPSHOT SAVED` / `⚠ NO DATA TO SAVE` |
| **№ 2** | `GPIO 13`<br>Pin 33 + Pin 34 (GND) | **РЕФЕРЕНС** (`_capture_tmp_reference()`) | `★ REFERENCE CAPTURED` | **Сменить палитру карты** (`_cycle_gpr_palette()`) | `🎨 PALETTE: <NAME>` |
| **№ 3** | `GPIO 21`<br>Pin 40 + Pin 39 (GND) | **ГЛУБИНА +0.5 м** (`_adjust_depth(+0.5)`) | `▲ DEPTH: X.X m` | **Переключить режим** (`GPR` ↔ `B-SCAN`) | `📡 MODE: GPR` / `BSCAN` |
| **№ 4** | `GPIO 20`<br>Pin 38 + Pin 25 (GND) | **ГЛУБИНА −0.5 м** (`_adjust_depth(-0.5)`) | `▼ DEPTH: X.X m` | **Переключить Field View** (`_toggle_field_view()`) | `🖥 FIELD VIEW: ON` / `OFF` |

---

## ✨ Нововведения интерфейса v2

| Компонент | Описание | Файл, класс и методы |
| :--- | :--- | :--- |
| **Верхняя панель `FieldHudBar`** | Тёмная тактическая панель телеметрии: `SCANNING / STANDBY` + частота в `Hz`, `DEPTH: X.X m`, `REF: ACTIVE / NONE`, `SNR`, `PEAK: X.XX m`, `TGT: X.XX m`, кнопка `FIELD VIEW [F11]`. | `field_hud.py`: `FieldHudBar` (`update_status`, `update_depth`, `update_reference`, `update_snr`, `update_peak`, `update_target`, `set_field_view_active`)<br>`app_window_ui_mixin.py`: `_build_ui()`, `_update_field_hud()`, `_toggle_field_view()`<br>`app_window_pipeline_mixin.py`: расчёт FPS и вызов `_update_field_hud()` в `_poll_rings()` |
| **Всплывающие уведомления `OsdBanner`** | Полупрозрачный центрированный баннер поверх `_plot_stack` с `WA_TransparentForMouseEvents`, показывается на `1.2 с` при любом нажатии. | `field_hud.py`: `OsdBanner.show_message()`<br>`app_window_ui_mixin.py`: `_show_osd()`<br>`app_window_control_button_mixin.py`: слоты `_on_gpio_*` |
| **Маркер пика отражения** | Оранжевая пунктирная линия (`pg.InfiniteLine`) с подписью `▲ PEAK: X.XX m` на максимуме амплитуды ниже мёртвой зоны `0.2 м`. Скрывается при пустом кадре или в `objects_only`. | `gpr_plot_mixin.py`: `_ensure_gpr_plot_items()`, `_update_gpr_peak_marker()`, `_hide_gpr_peak_marker()` |
| **Split-Screen (2D GPR + Live A-Scan)** | Страница GPR делится `3:1` на 2D-радарограмму слева и живую осциллограмму A-Scan справа с общей осью `Range (m)`. | `app_window_ui_mixin.py`: `_build_gpr_plot_page()`, `_set_plot_mode()`<br>`gpr_plot_mixin.py`: `_configure_gpr_ascan_axes()`, `_clear_gpr_ascan()`, `_update_gpr_peak_marker()` |
| **Тактические прицелы целей (`gpr_points`)** | Внешние кольца (`_gpr_target_rings_item`), перекрестия (`_gpr_points_item`) и тёмные плашки `TGT #N: Z=...m (...)` с фильтрацией `np.isfinite`. | `gpr_plot_mixin.py`: `_draw_gpr_heatmap()`, `_draw_gpr_objects_only()` |
| **Индикатор SNR / контакта антенны** | Динамический диапазон (пик / медиана шумового фона в дБ ниже `0.2 м`): `GOOD` (≥ 12 дБ), `FAIR` (6–12 дБ), `WEAK` (< 6 дБ). | `gpr_plot_mixin.py`: `_update_gpr_peak_marker()`<br>`field_hud.py`: `FieldHudBar.update_snr()` |
| **Палитры карты GPR** | Циклическое переключение 4 палитр (`EMERALD`, `INFERNO`, `VIRIDIS`, `GRAYSCALE`) с мгновенным обновлением `LookupTable`. | `gpr_plot_mixin.py`: `_GPR_PALETTES`, `_cycle_gpr_palette()` |
| **Тактический Splash Screen** | `QSplashScreen` (`680×340`, тёмная тема, статус инициализации) при запуске GUI в не-headless режиме. | `field_hud.py`: `create_tactical_splash()`<br>`main.py`: `main()` |

---

## 📡 Архитектура Live A-Scan

В исходной версии отдельный Live A-Scan в режиме GPR отсутствовал — `QStackedWidget` отображал только 2D-радарограмму `_gpr_plot`.

### Источник данных и агрегация профиля

- **Источник:** в `AppWindowGprPlotMixin._draw_gpr_heatmap()` из `ResultCollection` (формируется C++ процессорами `GprProcessor` / `LegacyGprProcessor`) извлекается payload `gpr_accumulator` (`kind=3`):
  - `image` — матрица интенсивности `float32`, `axisOrder="row-major"`, ось `0` (строки) — глубина `y_axis`, ось `1` (столбцы) — поперечная координата `x_axis`.
- **Проверки безопасности:** `image.ndim == 2`, `image.size > 0`, `y_axis.size > 0`, `image.shape[0] == y_axis.size`. Нечисловые значения заменяются на `0.0`:
  ```python
  clean_image = np.where(np.isfinite(image), image, 0.0)
  ```
- **Агрегация по трассам:** для каждой глубины `y` берётся максимальная амплитуда по всем `x`:
  ```python
  full_profile = np.max(clean_image, axis=1)
  ```
- **Отрисовка:** кривая `self._gpr_ascan_curve` (`pg.PlotDataItem` с заливкой) строится как `x=full_profile, y=y_axis`, диапазон X — `[0.0, max(amp_max * 1.1, 1e-3)]`.

### Компоновка Split-Screen и синхронизация

- **Разметка:** в `AppWindowUiMixin._build_gpr_plot_page()` создан `self._gpr_split_container` (`QHBoxLayout`, отступы `0`, зазор `6 px`):
  - `self._gpr_plot` (`stretch=3`, ~75%) — 2D-карта GPR;
  - `self._gpr_ascan_plot` (`stretch=1`, ~25%) — Live A-Scan.
- **Синхронизация оси `Range (m)`:** в `_draw_gpr_heatmap()` и `_draw_gpr_objects_only()` обоим графикам передаются идентичные `setYRange(y_display_min, visible_z_max, padding=0.0)`. Кнопки `Depth +` / `Depth -` масштабируют оба графика синхронно.
- **Мёртвая зона (0–0.2 м):** на оба графика в `_ensure_gpr_plot_items()` добавлены `pg.LinearRegionItem(values=(0.0, 0.2), orientation="horizontal", movable=False)` с заливкой `rgba(255, 82, 82, 26)`.
- **Максимум отражения:** `peak_depth` (максимум `full_profile` при `y_axis >= 0.2`) отображается пунктиром на 2D-карте (`_gpr_peak_line`), линией на A-Scan (`_gpr_ascan_peak_line`) и оранжевой точкой на кривой (`_gpr_ascan_peak_dot`).

---

## 🌿 Ветки, коммиты и восстановление

Удалённый репозиторий (`origin`): `https://github.com/LANDST0NE/Georadar.git`

| Коммит | Ветки (локальные / GitHub) | Состояние проекта и интерфейса |
| :--- | :--- | :--- |
| **`e23376c`** | `design` *(текущая)*<br>`origin/design` | **Полевой интерфейс v2 (полный):** Split-Screen (2D GPR + Live A-Scan), тактические прицелы по `gpr_points`, Long-Press `0.8 с` (снапшоты, 4 палитры, смена режима, Field View), индикатор `SNR`, тактический `Splash Screen`. |
| **`5eadd62`** | Предыдущий коммит в `design` | **Минималистичный HUD v1:** `FieldHudBar` (статус, глубина, референс, пик), `OsdBanner` (1.2 с), линия пика `_gpr_peak_line` (без A-Scan, прицелов, SNR и Long-Press). |
| **`f0c733c`** | `master`<br>`origin/working` | **Исходный рабочий интерфейс с 4 кнопками:** автозапуск `autostart.sh`, 4 кнопки `gpiozero` (`bounce_time=0.03`, toggle Start/Stop, Reference, Depth+/-) и `native`-конфиги, классический интерфейс без HUD. |
| **`70efa7b`** | Базовый коммит в истории | Первичная версия автозапуска и GPIO (3 кнопки, `bounce_time=0.2`). |

### Переключение между версиями

**Полная версия v2** (актуальная ветка `design`):
```bash
git checkout design
git pull origin design
```

**Минималистичный HUD v1** (`5eadd62`):
```bash
git checkout 5eadd62
```

**Исходный интерфейс без HUD** (`f0c733c` / `master`):
```bash
git checkout master
# или из ветки на GitHub:
git checkout working
```

**Создать резервную ветку из любого коммита и отправить на GitHub:**
```bash
git checkout -b backup-hud-v1 5eadd62
git push -u origin backup-hud-v1
```

---

## 🔧 Восстановление на Raspberry Pi 5

Если нужно быстро откатить интерфейс из локального архива `~/old_gui_backup.tar.gz` и сохранить боевой конфиг `run_config.json.bak` (`native`):

```bash
# 1. Перейти в корень проекта на Raspberry Pi
cd /home/callisto/Documents/radar_system

# 2. Сохранить текущий боевой native-конфиг (если ещё не сохранён в .bak)
cp -n run_config.json ~/run_config.json.bak

# 3. Распаковать резервную копию исходного GUI поверх папки проекта
tar -xzvf ~/old_gui_backup.tar.gz -C /home/callisto/Documents/radar_system

# 4. Восстановить боевой native-конфиг из бэкапа
cp ~/run_config.json.bak /home/callisto/Documents/radar_system/run_config.json
cp ~/run_config.json.bak /home/callisto/Documents/radar_system/run_configs/run_config.json

# 5. Проверить, что в конфиге остался режим native
grep '"driver_mode"' /home/callisto/Documents/radar_system/run_config.json
```

**Чек-лист:**

- [ ] Перейти в корень проекта
- [ ] Сохранить боевой native-конфиг в `~/run_config.json.bak`
- [ ] Распаковать `~/old_gui_backup.tar.gz`
- [ ] Восстановить `run_config.json` в оба места
- [ ] Проверить `"driver_mode"` через `grep`
- [ ] Перезапустить приложение (`./autostart.sh`) или `sudo reboot`

> ⚠️ **После отката** перезапустите приложение через `./autostart.sh` или перезагрузите Raspberry Pi (`sudo reboot`).

---

## 📌 Итог

- **4 кнопки** на GPIO 5/13/21/20 с коротким (< 0.8 с) и длинным (≥ 0.8 с) нажатием.
- **Интерфейс v2** добавляет Split-Screen с Live A-Scan, тактические прицелы, SNR-индикатор, палитры и Splash Screen.
- **Актуальная ветка** — `design` (`e23376c`).
- **Откат** — через `git checkout <commit>` или распаковку `~/old_gui_backup.tar.gz` с восстановлением `run_config.json.bak`.

---

## 📄 Лицензия

Проект распространяется в соответствии с условиями, указанными в репозитории. Для уточнения свяжитесь с автором: [LANDST0NE](https://github.com/LANDST0NE).
