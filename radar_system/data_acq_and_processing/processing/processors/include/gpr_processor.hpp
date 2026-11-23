#pragma once

#include "object_approach_filter.hpp"
#include "processor_interface.hpp"

namespace radar::processing {

class GprProcessor final : public ProcessorInterface {
  public:
    [[nodiscard]] auto name() const -> std::string override;
    [[nodiscard]] auto process_collection(
        const config::RunConfig& run_config,
        const ipc::PreprocessedCollection& collection,
        std::span<const ipc::PreprocessedCollection> previous_collections,
        const ProcessingLiveConfig& live_config
    ) -> ipc::ResultCollection override;

  private:
    // Cross-frame "approach" track filter. Persists across collections because the
    // owning processor instance is long-lived (one per data_processor run).
    ObjectApproachFilter approach_filter_{};
};

class LegacyGprProcessor final : public ProcessorInterface {
  public:
    [[nodiscard]] auto name() const -> std::string override;
    [[nodiscard]] auto process_collection(
        const config::RunConfig& run_config,
        const ipc::PreprocessedCollection& collection,
        std::span<const ipc::PreprocessedCollection> previous_collections,
        const ProcessingLiveConfig& live_config
    ) -> ipc::ResultCollection override;
};

}  // namespace radar::processing
