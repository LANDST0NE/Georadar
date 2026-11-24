#pragma once

#include <cstdint>
#include <string>

#include "run_config.hpp"
#include "switch_driver.hpp"

namespace radar::drivers {

/**
 * @brief Runtime settings for the HMC349A GPIO switch driver.
 */
struct HMC349AMinimalDriverSettings {
    std::string name{};
    config::DriverMode mode = config::DriverMode::Native;
    std::uint32_t positions = 2;
    std::uint32_t default_position = 0;
    std::string gpio_chip = "/dev/gpiochip0";
    std::int32_t pin_a = 17;   ///< Control pin.
    bool invert_logic = false; ///< Invert control logic for position mapping.
};

/**
 * @brief Minimal HMC349A implementation for deterministic GPIO control.
 *
 * Native mode uses Linux GPIO character-device API (uAPI v2).
 * Mock mode keeps state in memory without touching hardware.
 */
class HMC349AMinimalDriver final : public SwitchDriver {
  public:
    explicit HMC349AMinimalDriver(HMC349AMinimalDriverSettings settings);
    ~HMC349AMinimalDriver() override;  // Leaves RF path safe even if close() was skipped.

    void open() override;
    void close() override;
    [[nodiscard]] auto position_count() const -> std::uint32_t override;
    void switch_to(std::uint32_t position) override;

  private:
    void open_native();
    void close_native();
    void switch_native(std::uint32_t position);

    HMC349AMinimalDriverSettings settings_{};
    bool is_open_ = false;
    std::uint32_t current_position_ = 0;

    int chip_fd_ = -1;
    int line_fd_ = -1;
};

}  // namespace radar::drivers
