#include "locator/payload_builder.hpp"

#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <iomanip>
#include <sstream>
#include <string>

#include <nlohmann/json.hpp>

namespace radar::locator {
namespace {

using Json = nlohmann::json;

constexpr const char* kGprPointsName = "gpr_points";
constexpr const char* kGprRegionCentersName = "gpr_region_centers";
constexpr std::uint32_t kMinTableColumns = 3U;  // [x_m, z_m, score, ...]

// Locate the first TableF32 payload matching one of the GPR object names.
// Returns nullptr if no usable payload is present in the collection.
[[nodiscard]] auto find_object_table(const ipc::ResultCollection& collection)
    -> const ipc::ResultPayload* {
    const ipc::ResultPayload* fallback = nullptr;
    for (const auto& payload : collection.collection_payloads) {
        if (payload.kind != ipc::ResultKind::TableF32) {
            continue;
        }
        if (payload.table_columns < kMinTableColumns) {
            continue;
        }
        if (payload.processing_name == kGprPointsName) {
            return &payload;
        }
        if (fallback == nullptr && payload.processing_name == kGprRegionCentersName) {
            fallback = &payload;
        }
    }
    return fallback;
}

// Quantise to one decimal place (0.1 m = decimetres). Equivalent to Python's
// `round(value, 1)` but explicit so behaviour does not silently depend on the
// local C library.
[[nodiscard]] auto quantise_to_decimetres(double value) -> double {
    return std::round(value * 10.0) / 10.0;
}

[[nodiscard]] auto passes_basic_filter(
    float x_m,
    float z_m,
    float score,
    float min_score
) -> bool {
    if (!std::isfinite(x_m) || !std::isfinite(z_m) || !std::isfinite(score)) {
        return false;
    }
    return score >= min_score;
}

[[nodiscard]] auto passes_visible_bounds(
    float x_m,
    float z_m,
    const VisibleBounds& bounds
) -> bool {
    return x_m >= bounds.x_min
        && x_m <= bounds.x_max
        && z_m >= bounds.z_min
        && z_m <= bounds.z_max;
}

// Render the current wall-clock time as "HH:MM:SS.mmm". Uses localtime to match
// the Python reference behaviour (which calls datetime.now() with no tz info).
[[nodiscard]] auto format_timestamp_now() -> std::string {
    using Clock = std::chrono::system_clock;
    const auto now = Clock::now();
    const auto seconds = std::chrono::time_point_cast<std::chrono::seconds>(now);
    const auto millis = std::chrono::duration_cast<std::chrono::milliseconds>(
        now - seconds
    ).count();

    const std::time_t epoch_seconds = Clock::to_time_t(seconds);
    std::tm broken_down{};
#if defined(_WIN32)
    localtime_s(&broken_down, &epoch_seconds);
#else
    localtime_r(&epoch_seconds, &broken_down);
#endif

    std::ostringstream stream;
    stream << std::put_time(&broken_down, "%H:%M:%S")
           << '.' << std::setw(3) << std::setfill('0') << millis;
    return stream.str();
}

// Wall-clock epoch milliseconds at packet-build time. Unlike the human-readable
// `tim` field (which has no date and rolls over at midnight), this is a
// monotonically increasing generation stamp consumers can use to compute the
// true age of a snapshot and detect a stalled pipeline.
[[nodiscard]] auto epoch_millis_now() -> std::int64_t {
    using Clock = std::chrono::system_clock;
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        Clock::now().time_since_epoch()
    ).count();
}

void append_u32_little_endian(std::vector<std::uint8_t>& buffer, std::uint32_t value) {
    buffer.push_back(static_cast<std::uint8_t>(value & 0xFFU));
    buffer.push_back(static_cast<std::uint8_t>((value >> 8U) & 0xFFU));
    buffer.push_back(static_cast<std::uint8_t>((value >> 16U) & 0xFFU));
    buffer.push_back(static_cast<std::uint8_t>((value >> 24U) & 0xFFU));
}

}  // namespace

auto observations_from_collection(
    const ipc::ResultCollection& collection,
    const FilterParams& filter
) -> std::vector<Observation> {
    const auto* payload = find_object_table(collection);
    if (payload == nullptr) {
        return {};
    }

    const std::uint32_t columns = payload->table_columns;
    if (columns == 0U) {
        return {};
    }
    const std::size_t row_count = payload->table_values.size() / columns;
    if (row_count == 0U) {
        return {};
    }

    std::vector<Observation> visible;
    visible.reserve(row_count);
    for (std::size_t row = 0; row < row_count; ++row) {
        const std::size_t base = row * static_cast<std::size_t>(columns);
        const float x_m = payload->table_values[base + 0U];
        const float z_m = payload->table_values[base + 1U];
        const float score = payload->table_values[base + 2U];

        if (!passes_basic_filter(x_m, z_m, score, filter.min_score)) {
            continue;
        }
        if (filter.visible_bounds.has_value()
            && !passes_visible_bounds(x_m, z_m, *filter.visible_bounds)) {
            continue;
        }
        visible.push_back({.crs = x_m, .dst = z_m});
    }

    if (!filter.draw_limits.has_value()) {
        std::vector<Observation> quantised;
        quantised.reserve(visible.size());
        for (const auto& observation : visible) {
            quantised.push_back({
                .crs = quantise_to_decimetres(observation.crs),
                .dst = quantise_to_decimetres(observation.dst),
            });
        }
        return quantised;
    }

    const auto& limits = *filter.draw_limits;
    if (visible.size() > limits.max_detected_objects) {
        return {};
    }
    const std::size_t kept = std::min<std::size_t>(visible.size(), limits.draw_top_objects);
    std::vector<Observation> result;
    result.reserve(kept);
    for (std::size_t index = 0; index < kept; ++index) {
        result.push_back({
            .crs = quantise_to_decimetres(visible[index].crs),
            .dst = quantise_to_decimetres(visible[index].dst),
        });
    }
    return result;
}

auto build_payload_json(
    const std::vector<Observation>& observations,
    std::uint32_t protocol_version,
    std::uint32_t status
) -> std::string {
    Json obs_array = Json::array();
    for (const auto& observation : observations) {
        obs_array.push_back({
            {"dst", observation.dst},
            {"crs", observation.crs},
        });
    }

    Json root{
        {"ver", protocol_version},
        {"tim", format_timestamp_now()},
        {"sts", status},
        {"obs", std::move(obs_array)},
    };

    // `gen` is a build-time generation stamp (epoch ms) that lets a consumer compute
    // a packet's true age and flag a cached/stalled snapshot — something `tim` cannot
    // express, having no date and rolling over at midnight. It is currently NOT sent;
    // set this flag to true to re-enable it (epoch_millis_now() is kept ready for that).
    constexpr bool kEmitGenerationStamp = false;
    if (kEmitGenerationStamp) {
        root["gen"] = epoch_millis_now();
    }

    return root.dump();
}

auto encode_packet(
    const std::string& payload_json,
    std::uint32_t device_id
) -> std::vector<std::uint8_t> {
    const auto payload_size = static_cast<std::uint32_t>(payload_json.size());
    std::vector<std::uint8_t> packet;
    packet.reserve(static_cast<std::size_t>(8U) + payload_json.size());

    append_u32_little_endian(packet, device_id);
    append_u32_little_endian(packet, payload_size);
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(payload_json.data());
    packet.insert(packet.end(), bytes, bytes + payload_json.size());
    return packet;
}

}  // namespace radar::locator
