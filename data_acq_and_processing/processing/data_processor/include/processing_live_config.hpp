#pragma once

#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

namespace radar::processing {

enum class HistoryCommand {
    None,
    RemoveLast,
    ClearAll,
};

enum class LegacyGprMode {
    Point,
    Extended,
};

enum class LegacyGprReferenceMode {
    // t_ref = midpoint between the first and last event centers.
    FrameCenter,
    // t_ref = center of the first event. Useful when motion offsets should be
    // accumulated from frame start, e.g. for tagging frames by their head time.
    FirstTxEvent,
};

struct ProcessingLiveConfig {
    std::string processor_mode = "pass_through";
    std::string pass_through_channel = "s21";
    bool pass_through_fixed_y_enabled = false;
    float pass_through_y_min_db = -100.0F;
    float pass_through_y_max_db = 0.0F;
    std::string bscan_axis = "abs";
    std::string bscan_channel = "s21";
    float bscan_cut_m = 0.824F;
    float bscan_max_depth_m = 1.0F;
    float bscan_gain = 1.0F;
    float bscan_start_freq_mhz = 100.0F;
    float bscan_stop_freq_mhz = 8800.0F;
    LegacyGprMode legacy_gpr_mode = LegacyGprMode::Point;
    std::vector<std::uint32_t> gpr_input_positions{};
    std::vector<std::uint32_t> gpr_output_positions{};
    float gpr_min_depth_m = 2.0F;
    float gpr_max_depth_m = 14.0F;
    float gpr_range_comp_power = 0.1F;
    float gpr_comp_power = 0.2F;
    // BP object-detection stop level, as a fraction of the global peak (Python
    // Horns_motion_3libre.py BP_OBJECT_MIN_FRAC); peaks below it are not objects.
    float gpr_object_min_frac = 0.7F;
    std::string gpr_score_mode = "combined";
    // Backprojection intra-sweep speed-correction mode: "int_minus" (full
    // correction) or "int_focus" (focusing residual only). Mirrors the Python
    // Horns_motion_3libre.py MOTION_CORRECTION_MODE selector.
    std::string gpr_motion_mode = "int_minus";
    float gpr_speed_m_s = 0.0F;
    float gpr_look_angle_deg = 0.0F;
    // Motion model parameters for the legacy GPR pipeline. The direction sign
    // selects which way later Tx-events appear deeper (+1) or shallower (-1).
    // Intra-sweep phase correction compensates the motion that happens *inside*
    // one Tx-sweep before the IFFT — it is independent of the per-pair coarse
    // tau shift and can be disabled without affecting the rest of the pipeline.
    // The reference mode picks the anchor used to compute dt_ref per event.
    float gpr_direction_sign = 1.0F;
    bool gpr_apply_freq_phase_correction = true;
    LegacyGprReferenceMode gpr_reference_mode = LegacyGprReferenceMode::FrameCenter;
    float gpr_snr_thresh = 4.5F;
    float gpr_snr_comp_max = 25.0F;
    float gpr_start_freq_mhz = 3000.0F;
    float gpr_stop_freq_mhz = 6000.0F;
    bool gpr_background_subtract_enabled = true;
    std::uint32_t gpr_background_mean_count = 10U;
    bool gpr_remove_sidelobe_objects_enabled = true;
    // BP image is computed in the y=imaging_plane_y_m slice of the 3D grid.
    // Default 0 keeps legacy 1D antenna layouts imaging in the antenna plane.
    float gpr_imaging_plane_y_m = 0.0F;
    // Coherent BP object visibility (window + the draw limits below) is applied in
    // the processor itself, matching Horns_motion_3libre.py — there is NO score
    // threshold for it. Only legacy GPR still thresholds, on a pair count.
    float legacy_gpr_min_visible_pair_count = 0.0F;
    std::uint32_t gpr_max_detected_objects_to_draw = 0;
    std::uint32_t gpr_draw_top_m_objects = 0;
    // Cross-frame approach filter: an object is shown only once it persists as a
    // motion-consistent track over this many consecutive frames (<= 1 disables it).
    std::uint32_t gpr_object_approach_min_frames = 3;
    // Visible X/Z window (metres). The locator clips broadcast objects to this
    // window so the socket emits only what the desktop plot actually shows.
    float gpr_visible_x_min_m = -2.0F;
    float gpr_visible_x_max_m = 2.0F;
    float gpr_visible_z_min_m = 0.0F;
    float gpr_visible_z_max_m = 14.0F;
    // When true, the data_processor ignores socket-supplied `vlc` updates and
    // keeps using `gpr_speed_m_s` from this file. Mirrored from the GUI's
    // "ignore socket speed" checkbox.
    bool ignore_socket_speed = false;
    bool reprocess_current_result = true;
    std::uint64_t history_command_seq = 0;
    HistoryCommand history_command = HistoryCommand::None;
};

class ProcessingLiveConfigLoader {
  public:
    explicit ProcessingLiveConfigLoader(std::string path);

    [[nodiscard]] auto current() const -> ProcessingLiveConfig;
    [[nodiscard]] auto refresh_if_needed() -> ProcessingLiveConfig;
    [[nodiscard]] auto revision() const -> std::uint64_t;

  private:
    [[nodiscard]] auto read_file_text() const -> std::string;

    std::string path_{};
    ProcessingLiveConfig current_{};
    std::string last_json_text_{};
    bool has_last_json_text_ = false;
    std::uint64_t revision_ = 0;
    std::chrono::steady_clock::time_point next_check_at_{};
};

}  // namespace radar::processing
