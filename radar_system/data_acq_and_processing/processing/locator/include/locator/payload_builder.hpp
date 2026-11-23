#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "locator/observation.hpp"
#include "shared_types.hpp"

namespace radar::locator {

// Inclusive bounds used to clip locator observations to a visible window.
struct VisibleBounds {
    float x_min = 0.0F;
    float x_max = 0.0F;
    float z_min = 0.0F;
    float z_max = 0.0F;
};

// Limits mirroring the GUI semantics: if the number of detected objects exceeds
// `max_detected_objects`, the result is intentionally empty (matches Python
// reference). Otherwise, at most `draw_top_objects` rows are emitted.
struct DrawLimits {
    std::uint32_t max_detected_objects = 0;
    std::uint32_t draw_top_objects = 0;
};

// Filter parameters for the payload builder. None of these fields couple to GUI
// state; they are resolved by the data_processor from the live processing config
// and passed in explicitly so the builder remains a pure function.
struct FilterParams {
    float min_score = 0.0F;
    std::optional<VisibleBounds> visible_bounds{};
    std::optional<DrawLimits> draw_limits{};
};

// Extract observations from one result collection.
//
// Mirrors `python_app/orchestration/gpr_locator.py::locator_observations_from_collection`:
//   * Looks for a `gpr_points` TableF32 payload first, then falls back to
//     `gpr_region_centers`. Both layouts encode `[x_m, z_m, score, ...]` rows.
//   * Drops rows with non-finite coordinates and those below `min_score`.
//   * If `visible_bounds` are provided, drops rows outside the inclusive window.
//   * If `draw_limits` are provided and the surviving count exceeds
//     `max_detected_objects`, returns an empty vector (the GUI's "too many to
//     trust" heuristic). Otherwise, keeps the first `draw_top_objects` rows.
//
// The function never throws; malformed payloads degrade to an empty result.
[[nodiscard]] auto observations_from_collection(
    const ipc::ResultCollection& collection,
    const FilterParams& filter
) -> std::vector<Observation>;

// Serialize a list of observations into the JSON payload format expected by
// locator clients: `{"ver": <n>, "tim": "HH:MM:SS.mmm", "sts": 1, "obs": [...]}`.
// Each observation contributes `{"dst": <m>, "crs": <m>}` with two-decimal
// quantisation.
[[nodiscard]] auto build_payload_json(
    const std::vector<Observation>& observations,
    std::uint32_t protocol_version,
    std::uint32_t status = 1U
) -> std::string;

// Wrap a JSON payload string into a framed wire packet:
// `<device_id:u32 LE><payload_len:u32 LE><payload bytes...>`.
[[nodiscard]] auto encode_packet(
    const std::string& payload_json,
    std::uint32_t device_id
) -> std::vector<std::uint8_t>;

}  // namespace radar::locator
