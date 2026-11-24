#pragma once

#include <vector>

#include "shared_types.hpp"

namespace radar::drivers {

/**
 * @brief One forward sweep acquired from the radar.
 *
 * All vectors must have equal size and aligned indices.
 */
struct SweepTrace {
    std::vector<float> frequency_hz{};
    std::vector<ipc::Complex32> s11{};
    std::vector<ipc::Complex32> s21{};
};

/**
 * @brief Minimal radar interface used by the sweep orchestrator.
 *
 * Implementations are expected to be lightweight: configuration is handled by
 * the Python layer, while this interface only opens/closes and acquires one
 * forward sweep.
 */
class RadarDriver {
  public:
    virtual ~RadarDriver() = default;

    /** @brief Open underlying transport and prepare acquisition. */
    virtual void open() = 0;
    /** @brief Release all allocated resources. */
    virtual void close() = 0;
    /** @brief Acquire one sweep containing the forward traces exposed by the driver. */
    [[nodiscard]] virtual auto acquire_sweep() -> SweepTrace = 0;

    /**
     * @brief Announce which switch combo the next `acquire_sweep` belongs to.
     *
     * Real radars are agnostic to this because the switch state itself decides
     * what they see. Mock drivers use it to synthesise per-combo variation so
     * downstream plots show eight distinct traces for an eight-combo run
     * instead of eight identical curves stacked on top of each other.
     *
     * Default implementation is a no-op so production drivers do not need to
     * override.
     */
    virtual void set_active_combo(const ipc::ComboKey& /*combo*/) {}
};

}  // namespace radar::drivers
